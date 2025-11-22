from flask import Blueprint, current_app, jsonify, request
import requests
import json
import re
import time
import logging

# Создаем Blueprint для маршрутов
routes_bp = Blueprint('routes', __name__)

# Эти функции будут импортированы из основного файла
# from sal import db, Item, call_llm_model, improve_resume_with_llm, improve_resume_with_retry, extract_years_from_experience, normalize_experience, normalize_skills, get_salary_range_from_api, improve_resume_with_salary_check, create_tables, logger

@routes_bp.get("/accept")
def list_items():
    """Получение всех резюме из базы данных"""
    from sal import Item, db
    items = Item.query.order_by(Item.id.asc()).all()
    return jsonify([item.to_dict() for item in items])

@routes_bp.post("/send")
def create_item():
    """Создание нового резюме в базе данных"""
    from sal import Item, db, normalize_skills, logger
    payload = request.get_json(silent=True) or {}
    vacancy_nm = payload.get("vacancy_nm")
    experience = payload.get("experience")
    key_skills = payload.get("key_skills")
    locate = payload.get("locate")
    
    if not all([vacancy_nm, locate, experience]):
        return jsonify({"error": "not all data entered"}), 400
    
    skills_list = normalize_skills(key_skills)
    skills_db = ", ".join(skills_list)
    
    try:
        item = Item(
            vacancy_nm=vacancy_nm,
            experience=experience, 
            key_skills=skills_db,  
            locate=locate
        )
        db.session.add(item)
        db.session.commit()
        
        item_dict = item.to_dict()
        item_dict["key_skills"] = skills_list
        return jsonify(item_dict), 201
    except Exception as e:
        db.session.rollback()
        logger.error(f"Database error: {e}")
        return jsonify({"error": "failed to save item"}), 500

#ходим в API
@routes_bp.post("/salary-range")
def salary_range():
    from sal import current_app, normalize_skills
    payload = request.get_json(silent=True) or {}
    role = payload.get("role")
    region = payload.get("region")
    experience_years = payload.get("experience_years")
    skills = payload.get("skills", [])
    
    if not all([role, experience_years, region]):
        return jsonify({"error": "role, experience_years and region are required"}), 400

    if isinstance(skills, str):
        skills_str = [skill.strip() for skill in skills.split(",") if skill.strip()]
    elif isinstance(skills, list):
        skills_str = [str(skill).strip() for skill in skills if str(skill).strip()]
    else:
        return jsonify({"error": "skills must be a list or comma-separated string"}), 400
   
    api_url = current_app.config.get("SALARY_API_URL")#Проверяется наличие URL внешнего API в конфигурации приложения
    if not api_url:
        return jsonify({"error": "external salary API is not configured"}), 503
        
    resume_payload = {
        "vacancy_nm": role,
        "region": region,
        "experience_years": experience_years,
        "key_skills": skills_str,
    }

    headers = {}
    token = current_app.config.get("SALARY_API_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"  # пример добавления токена

    try:
        response = requests.post(api_url+"/api/predict", json=resume_payload, headers=headers, timeout=10)#*
        response.raise_for_status()
    except requests.HTTPError as exc:
        current_app.logger.warning("salary API returned error: %s", exc)
        return jsonify({"error": "salary API error", "details": str(exc)}), 502
    except requests.RequestException as exc:
        current_app.logger.exception("salary API unreachable: %s", exc)
        return jsonify({"error": "salary API unreachable"}), 502

    try:
        result = response.json()
    except ValueError:
        current_app.logger.error("salary API returned non-JSON payload")
        return jsonify({"error": "salary API returned invalid data"}), 502

    return jsonify(
        {
            "salary_range": {
                "min": result.get("min"),
                "max": result.get("max")
            },       
        }
    )

@routes_bp.post("/improve-resume")
def improve_resume():
    """Улучшение резюме с помощью LLM с автоматическими повторными попытками"""
    from sal import current_app, normalize_skills, improve_resume_with_retry
    payload = request.get_json(silent=True) or {}
    vacancy_nm = payload.get("vacancy_nm")
    experience = payload.get("experience")
    key_skills = payload.get("key_skills")
    locate = payload.get("locate")
    max_attempts = payload.get("max_attempts", current_app.config.get("MAX_LLM_ATTEMPTS", 15))
    
    if not all([vacancy_nm, experience, locate]):
        return jsonify({"error": "vacancy_nm, experience and locate are required"}), 400

    skills_db = ", ".join(normalize_skills(key_skills))

    resume_data = {
        "vacancy_nm": vacancy_nm,
        "experience": experience,
        "key_skills": skills_db,
        "locate": locate
    }

    result = improve_resume_with_retry(resume_data, max_attempts)
    
    if not result["success"]:
        return jsonify({"error": result["error"]}), 500

    response_data = {
        "success": True,
        "original_resume": resume_data,
        "improved_resume": result["improved_data"],
        "attempts_info": {
            "total_attempts": result["total_attempts"],
            "final_attempt": result["final_attempt"]
        }
    }
    
    if payload.get("verbose", False):
        response_data["all_attempts"] = result["all_attempts"]
    
    return jsonify(response_data)

@routes_bp.post("/improve-and-compare")
def improve_and_compare():
    """Улучшение резюме и сравнение зарплат до и после с повторными попытками"""
    from sal import current_app, normalize_skills, get_salary_range_from_api, improve_resume_with_salary_check
    payload = request.get_json(silent=True) or {}
    vacancy_nm = payload.get("vacancy_nm")
    experience = payload.get("experience")
    key_skills = payload.get("key_skills")
    locate = payload.get("locate")
    max_attempts = payload.get("max_attempts", current_app.config.get("MAX_LLM_ATTEMPTS", 15))
    
    if not all([vacancy_nm, experience, locate]):
        return jsonify({"error": "vacancy_nm, experience and locate are required"}), 400

    skills_db = ", ".join(normalize_skills(key_skills))

    # Исходное резюме
    original_resume = {
        "vacancy_nm": vacancy_nm,
        "experience": experience,
        "key_skills": skills_db,
        "locate": locate
    }

    # Получаем исходную зарплату
    salary_result = get_salary_range_from_api(original_resume)
    if "error" in salary_result:
        return jsonify({"error": salary_result["error"], "details": salary_result.get("details", "")}), 502

    original_salary = salary_result["salary_range"]

    # Улучшаем резюме с проверкой зарплаты после каждого улучшения
    improvement_result = improve_resume_with_salary_check(original_resume, max_attempts)
    
    if not improvement_result["success"]:
        return jsonify({"error": improvement_result["error"]}), 500

    improved_data = improvement_result["improved_data"]
    improved_salary = improvement_result.get("improved_salary", {})
    salary_improvement = improvement_result.get("salary_improvement", 0)
    found_improvement = improvement_result.get("found_improvement", False)

    # Сравниваем результаты и определяем успешность
    original_avg = (original_salary["min"] + original_salary["max"]) / 2
    improved_avg = (improved_salary.get("min", 0) + improved_salary.get("max", 0)) / 2
    
    # Успешность определяется разницей зарплат
    is_successful = salary_improvement > 0

    return jsonify({
        "success": is_successful,
        "found_improvement": found_improvement,
        "salary_comparison": {
            "original_salary": original_salary,
            "improved_salary": improved_salary,
            "salary_difference": round(salary_improvement, 2),
            "improvement_percentage": round((salary_improvement / original_avg) * 100, 2) if original_avg > 0 else 0
        },
        "original_resume": original_resume,
        "improved_resume": improved_data,
        "recommendations": improved_data.get("recommendations", []),
        "attempts_info": {
            "total_attempts": improvement_result["total_attempts"],
            "final_attempt": improvement_result["final_attempt"],
            "actual_improvement_attempt": improvement_result.get("final_attempt", improvement_result["total_attempts"])
        }
    })