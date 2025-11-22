from __future__ import annotations

from flask import Flask, current_app, jsonify, request
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy.exc import SQLAlchemyError
import requests
import os
import json
import re
import time
import logging

# Configure and initialize Flask + SQLite
app = Flask(__name__)
app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///app.db"
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["SALARY_API_URL"] = "http://case-2.hack.prodcontest.ru:8082"
app.config["SALARY_API_TOKEN"] = os.getenv("SALARY_API_TOKEN")
app.config["OLLAMA_URL"] = "http://localhost:11434/api/generate"
app.config["OLLAMA_MODEL"] = "gemma3:4b"
app.config["MAX_LLM_ATTEMPTS"] = 15
db = SQLAlchemy(app)

# Настройка логирования
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


class Item(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    vacancy_nm = db.Column(db.String(120), nullable=False)
    experience = db.Column(db.String(120), nullable=False)
    key_skills = db.Column(db.String(120), nullable=False)
    locate = db.Column(db.String(120), nullable=False)

    def to_dict(self) -> dict[str, str | int | list[str]]:
        return {
            "id": self.id, 
            "vacancy_nm": self.vacancy_nm,
            "experience": self.experience, 
            "key_skills": self.key_skills, 
            "locate": self.locate
        }


def create_tables() -> None:
    """Ensure tables exist before the first request hits the app."""
    with app.app_context():
        db.create_all()


def call_llm_model(prompt: str, temperature: float = 0.7) -> str:
    """Вызов LLM модели Ollama"""
    ollama_url = current_app.config.get("OLLAMA_URL")
    model_name = current_app.config.get("OLLAMA_MODEL")
    
    if not ollama_url:
        return None

    payload = {
        "model": model_name,
        "prompt": prompt,
        "stream": False,
        "options": {
            "temperature": temperature,
            "top_p": 0.9,
            "top_k": 40,
            "num_predict": 2000
        }
    }

    try:
        response = requests.post(ollama_url, json=payload, timeout=120)
        response.raise_for_status()
        result = response.json()
        return result['response']
    except requests.HTTPError as exc:
        current_app.logger.warning("LLM API returned error: %s", exc)
        return None
    except requests.RequestException as exc:
        current_app.logger.exception("LLM API unreachable: %s", exc)
        return None


def improve_resume_with_llm(resume_data: dict, attempt: int = 1) -> dict:
    """Улучшение резюме с помощью LLM с повторными попытками"""
    
    strategies = [
        "Сделай умеренные улучшения, сохраняя реалистичность.",
        "Сосредоточься на повышении уровня должности и профессиональных формулировках.",
        "Добавь современные технологии и расширь список навыков.",
        "Сделай более агрессивные улучшения для максимального эффекта.",
        "Попробуй креативный подход с нестандартными формулировками.",
        "Улучши формулировки опыта работы, сделай их более результативными.",
        "Добавь специализированные навыки для конкретной индустрии.",
        "Сосредоточься на управленческих и лидерских качествах.",
        "Добавь международный опыт и знания языков.",
        "Улучши технические навыки и инструменты.",
        "Сделай акцент на проектах и достижениях.",
        "Добавь сертификаты и дополнительное образование.",
        "Улучши soft skills и межличностные навыки.",
        "Сосредоточься на цифровой трансформации и инновациях.",
        "Добавь экспертизу в конкретных методологиях и фреймворках."
    ]
    
    strategy = strategies[min(attempt - 1, len(strategies) - 1)]
    
    prompt = f"""
Ты - профессиональный HR-консультант. {strategy}

Исходные данные резюме:
- Должность: {resume_data['vacancy_nm']}
- Опыт работы: {resume_data['experience']}
- Ключевые навыки: {resume_data['key_skills']}
- Регион: {resume_data['locate']}

Верни ТОЛЬКО JSON в формате:
{{
    "improved_vacancy_nm": "улучшенная должность",
    "improved_experience": "улучшенный опыт работы в годах (например: '5 лет', '3 года', '1 год')",
    "improved_key_skills": "улучшенные навыки через запятую",
    "improved_locate": "улучшенный регион",
    "recommendations": [
        "рекомендация 1 по улучшению",
        "рекомендация 2 по улучшению", 
        "рекомендация 3 по улучшению",
        "рекомендация 4 по улучшению",
        "рекомендация 5 по улучшению"
    ]
}}

ВАЖНО: В improved_experience должно быть указано количество лет опыта (например: '5 лет', '3 года', '1 год').
Рекомендации должны быть конкретными и полезными для повышения зарплаты.
Не добавляй никаких комментариев или дополнительного текста!
"""

    temperature = 0.3 + (attempt * 0.05)
    llm_response = call_llm_model(prompt, min(temperature, 1.0))
    
    if not llm_response:
        return {"success": False, "error": "LLM service unavailable", "attempt": attempt}

    try:
        cleaned = re.sub(r'```json|```', '', llm_response).strip()
        json_match = re.search(r'\{[^{}]*(?:[^{}]*\{[^{}]*\}[^{}]*)*[^{}]*\}', cleaned, re.DOTALL)
        
        if json_match:
            json_str = json_match.group()
            data = json.loads(json_str)
            
            required_fields = ['improved_vacancy_nm', 'improved_experience', 'improved_key_skills', 'improved_locate', 'recommendations']
            if all(field in data for field in required_fields):
                return {
                    "success": True,
                    "improved_data": data,
                    "attempt": attempt,
                    "strategy": strategy
                }
    except Exception as e:
        current_app.logger.error(f"Failed to parse LLM response on attempt {attempt}: {e}")
        current_app.logger.error(f"LLM response was: {llm_response}")

    return {"success": False, "error": "Failed to parse LLM response", "attempt": attempt}


def improve_resume_with_retry(resume_data: dict, max_attempts: int = None) -> dict:
    """Улучшение резюме с повторными попытками до успеха"""
    if max_attempts is None:
        max_attempts = current_app.config.get("MAX_LLM_ATTEMPTS", 15)
    
    attempts = []
    
    for attempt in range(1, max_attempts + 1):
        logger.info(f"Attempt {attempt} to improve resume...")
        
        result = improve_resume_with_llm(resume_data, attempt)
        attempts.append(result)
        
        if result["success"]:
            logger.info(f"Successfully improved resume on attempt {attempt}")
            return {
                "success": True,
                "improved_data": result["improved_data"],
                "total_attempts": attempt,
                "all_attempts": attempts,
                "final_attempt": attempt
            }
        
        time.sleep(2)
    
    logger.warning(f"All {max_attempts} attempts failed")
    return {
        "success": False,
        "error": f"All {max_attempts} attempts failed to improve resume",
        "total_attempts": max_attempts,
        "all_attempts": attempts
    }


def extract_years_from_experience(experience: str) -> int:
    """Извлекает количество лет опыта из текстового описания"""
    if not experience:
        return 0
        
    experience_lower = experience.lower().strip()
    
    # Поиск чисел в тексте
    numbers = re.findall(r'\d+', experience_lower)
    if numbers:
        return int(numbers[0])
    
    # Поиск по ключевым словам
    if any(word in experience_lower for word in ['нет', 'без', 'no', 'не было', 'без опыта', 'стажер', 'intern']):
        return 0
    elif any(word in experience_lower for word in ['менее года', 'меньше года', 'полгода', '0.5']):
        return 0
    elif any(word in experience_lower for word in ['год', '1 год', '1-2']):
        return 1
    elif any(word in experience_lower for word in ['2 года', '2-3', '1-3']):
        return 2
    elif any(word in experience_lower for word in ['3 года', '3-4', '2-4']):
        return 3
    elif any(word in experience_lower for word in ['4 года', '4-5', '3-5']):
        return 4
    elif any(word in experience_lower for word in ['5 лет', '5-6', '4-6']):
        return 5
    elif any(word in experience_lower for word in ['6 лет', '6-7', '5-7']):
        return 6
    elif any(word in experience_lower for word in ['7 лет', '7-8', '6-8']):
        return 7
    elif any(word in experience_lower for word in ['8 лет', '8-9', '7-9']):
        return 8
    elif any(word in experience_lower for word in ['9 лет', '9-10', '8-10']):
        return 9
    elif any(word in experience_lower for word in ['10+', 'более 10', 'свыше 10']):
        return 10
    else:
        return 3  # Значение по умолчанию


def normalize_experience(experience: str) -> str:
    """Нормализация опыта работы в формат, ожидаемый API"""
    years = extract_years_from_experience(experience)
    
    if years == 0:
        return "noExperience"
    elif 1 <= years <= 3:
        return "between1And3"
    elif 4 <= years <= 6:
        return "between3And6"
    else:  # 7+ лет
        return "moreThan6"


def normalize_skills(skills: str) -> list[str]:
    """Нормализация навыков в список"""
    if isinstance(skills, list):
        return [str(skill).strip() for skill in skills if str(skill).strip()]
    elif isinstance(skills, str):
        return [skill.strip() for skill in skills.split(",") if skill.strip()]
    else:
        return []


def get_salary_range_from_api(resume_data: dict) -> dict:
    """Получение вилки зарплаты из внешнего API"""
    api_url = current_app.config.get("SALARY_API_URL")
    if not api_url:
        return {"error": "external salary API is not configured"}

    # Нормализуем данные для API
    normalized_experience = normalize_experience(resume_data["experience"])
    normalized_skills = normalize_skills(resume_data["key_skills"])

    resume_payload = {
        "vacancy_nm": resume_data["vacancy_nm"],
        "experience": normalized_experience,
        "key_skills": normalized_skills,
        "locate": resume_data["locate"],
    }
    
    headers = {"Content-Type": "application/json"}
    token = current_app.config.get("SALARY_API_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"

    try:
        logger.info(f"Sending request to salary API: {api_url}/api/predict")
        logger.info(f"Payload: {resume_payload}")
        
        response = requests.post(
            f"{api_url}/api/predict", 
            json=resume_payload, 
            headers=headers, 
            timeout=30
        )
        
        logger.info(f"Response status: {response.status_code}")
        logger.info(f"Response headers: {dict(response.headers)}")
        
        response.raise_for_status()
        
    except requests.HTTPError as exc:
        error_detail = f"HTTP Error: {exc.response.status_code} - {exc.response.text}"
        logger.error(f"Salary API HTTP error: {error_detail}")
        return {"error": "salary API error", "details": error_detail}
    except requests.RequestException as exc:
        error_detail = f"Request Exception: {str(exc)}"
        logger.error(f"Salary API request error: {error_detail}")
        return {"error": "salary API unreachable", "details": error_detail}

    try:
        result = response.json()
        logger.info(f"Salary API response: {result}")
        
        if "min" in result and "max" in result:
            return {
                "salary_range": {
                    "min": result.get("min", 0),
                    "max": result.get("max", 0)
                }
            }
        elif "salary_range" in result:
            return result
        else:
            logger.error(f"Unexpected API response format: {result}")
            return {"error": "Unexpected API response format", "response": result}
            
    except ValueError as e:
        logger.error(f"Salary API returned non-JSON payload: {response.text}")
        return {"error": "salary API returned invalid data", "response_text": response.text}


def improve_resume_with_salary_check(original_resume: dict, max_attempts: int = None) -> dict:
    """Улучшение резюме с проверкой зарплаты после каждого успешного улучшения"""
    if max_attempts is None:
        max_attempts = current_app.config.get("MAX_LLM_ATTEMPTS", 15)
    
    attempts = []
    best_improvement = None
    best_salary_improvement = 0
    
    # Получаем исходную зарплату
    original_salary_result = get_salary_range_from_api(original_resume)
    if "error" in original_salary_result:
        return {
            "success": False,
            "error": f"Cannot get original salary: {original_salary_result['error']}",
            "total_attempts": 0,
            "all_attempts": []
        }
    
    original_salary = original_salary_result["salary_range"]
    original_avg = (original_salary["min"] + original_salary["max"]) / 2
    
    for attempt in range(1, max_attempts + 1):
        logger.info(f"Attempt {attempt} to improve resume with salary check...")
        
        result = improve_resume_with_llm(original_resume, attempt)
        attempts.append(result)
        
        if result["success"]:
            # Проверяем, улучшилась ли зарплата
            improved_resume = {
                "vacancy_nm": result["improved_data"]["improved_vacancy_nm"],
                "experience": result["improved_data"]["improved_experience"],
                "key_skills": result["improved_data"]["improved_key_skills"],
                "locate": result["improved_data"]["improved_locate"]
            }
            
            improved_salary_result = get_salary_range_from_api(improved_resume)
            
            if "error" not in improved_salary_result:
                improved_salary = improved_salary_result["salary_range"]
                improved_avg = (improved_salary["min"] + improved_salary["max"]) / 2
                salary_improvement = improved_avg - original_avg
                
                logger.info(f"Attempt {attempt}: Salary improvement = {salary_improvement}")
                
                # Сохраняем лучшее улучшение
                if salary_improvement > best_salary_improvement:
                    best_salary_improvement = salary_improvement
                    best_improvement = {
                        "improved_data": result["improved_data"],
                        "improved_salary": improved_salary,
                        "salary_improvement": salary_improvement,
                        "attempt": attempt
                    }
                
                # Если достигли значительного улучшения, можно остановиться
                if salary_improvement > 10000:  # Порог улучшения в 10000 рублей
                    logger.info(f"Significant salary improvement achieved on attempt {attempt}")
                    return {
                        "success": True,
                        "improved_data": result["improved_data"],
                        "improved_salary": improved_salary,
                        "salary_improvement": salary_improvement,
                        "total_attempts": attempt,
                        "all_attempts": attempts,
                        "final_attempt": attempt,
                        "found_improvement": True
                    }
        
        time.sleep(2)
    
    # Если дошли до конца, возвращаем лучшее улучшение (если есть)
    if best_improvement and best_salary_improvement > 0:
        logger.info(f"Best improvement found on attempt {best_improvement['attempt']} with salary improvement {best_salary_improvement}")
        return {
            "success": True,
            "improved_data": best_improvement["improved_data"],
            "improved_salary": best_improvement["improved_salary"],
            "salary_improvement": best_salary_improvement,
            "total_attempts": max_attempts,
            "all_attempts": attempts,
            "final_attempt": best_improvement["attempt"],
            "found_improvement": True
        }
    elif best_improvement:
        # Есть улучшенное резюме, но зарплата не выросла
        logger.info(f"Resume improved but salary didn't increase")
        return {
            "success": True,
            "improved_data": best_improvement["improved_data"],
            "improved_salary": best_improvement["improved_salary"],
            "salary_improvement": best_salary_improvement,
            "total_attempts": max_attempts,
            "all_attempts": attempts,
            "final_attempt": best_improvement["attempt"],
            "found_improvement": False
        }
    else:
        logger.warning(f"All {max_attempts} attempts failed to improve resume")
        return {
            "success": False,
            "error": f"All {max_attempts} attempts failed to improve resume",
            "total_attempts": max_attempts,
            "all_attempts": attempts
        }


@app.get("/accept")
def list_items():
    """Получение всех резюме из базы данных"""
    items = Item.query.order_by(Item.id.asc()).all()
    return jsonify([item.to_dict() for item in items])


@app.post("/send")
def create_item():
    """Создание нового резюме в базе данных"""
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


@app.post("/salary-range")
def salary_range():
    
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

#отправка данных в внешний API
@app.post("/improve-resume")
def improve_resume():
    """Улучшение резюме с помощью LLM с автоматическими повторными попытками"""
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


@app.post("/improve-and-compare")
def improve_and_compare():
    """Улучшение резюме и сравнение зарплат до и после с повторными попытками"""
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

if __name__ == "__main__":
    create_tables()
    app.run(host="0.0.0.0", port=5001)