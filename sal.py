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
from functools import lru_cache
# Импортируем маршруты
from routes import routes_bp

# Configure and initialize Flask + SQLite
app = Flask(__name__)
app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///app.db"
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["SALARY_API_URL"] = "http://case-2.hack.prodcontest.ru:8082"
app.config["SALARY_API_TOKEN"] = os.getenv("SALARY_API_TOKEN")
app.config["OLLAMA_URL"] = "http://localhost:11434/api/generate"
app.config["OLLAMA_MODEL"] = "gemma3:4b"
app.config["MAX_LLM_ATTEMPTS"] = 3
db = SQLAlchemy(app)

# Регистрируем маршруты
app.register_blueprint(routes_bp)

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

_experience_cache = {}
_skills_cache = {}

def create_tables() -> None:
    """Ensure tables exist before the first request hits the app."""
    with app.app_context():
        db.create_all()


def call_llm_model(prompt: str, temperature: float = 0.7) -> str:
    """Вызов LLM модели Ollama с оптимизацией"""
    ollama_url = current_app.config.get("OLLAMA_URL")
    model_name = current_app.config.get("OLLAMA_MODEL")
    
    if not ollama_url:
        return None

    payload = {
        "model": model_name,
        "prompt": prompt,
        "stream": False,
        "options": {
            "temperature": min(temperature, 1.0),  # Гарантируем корректный диапазон
            "top_p": 0.9,
            "top_k": 20,
            "num_predict": 800  # Уменьшено для ускорения
        }
    }

    try:
        # Уменьшен таймаут
        response = requests.post(ollama_url, json=payload, timeout=60)
        response.raise_for_status()
        result = response.json()
        return result.get('response')
    except requests.HTTPError as exc:
        current_app.logger.warning("LLM API error: %s", exc)
        return None
    except requests.RequestException as exc:
        current_app.logger.warning("LLM API unreachable: %s", exc)
        return None


def improve_resume_with_llm(resume_data: dict, attempt: int = 1) -> dict:
    """Улучшение резюме с помощью LLM с оптимизацией"""
    
    # Сокращенный список стратегий для ускорения
    strategies = [
        "Сделай умеренные улучшения, сохраняя реалистичность.",
        "Сосредоточься на повышении уровня должности.",
        "Добавь современные технологии и расширь навыки.",
        "Сделай более агрессивные улучшения.",
        "Улучши формулировки опыта работы.",
    ]
    
    strategy = strategies[min(attempt - 1, len(strategies) - 1)]
    
    # Оптимизированный промпт
    prompt = f"""Ты - HR-консультант. {strategy}

Данные:
- Должность: {resume_data['vacancy_nm']}
- Опыт: {resume_data['experience']}
- Навыки: {resume_data['key_skills']}
- Регион: {resume_data['locate']}

Верни JSON:
{{
    "improved_vacancy_nm": "должность",
    "improved_experience": "опыт в годах",
    "improved_key_skills": "навыки через запятую",
    "improved_locate": "регион",
    "recommendations": ["рекомендация 1", "рекомендация 2", "рекомендация 3"]
}}"""

    temperature = 0.3 + (attempt * 0.05)
    llm_response = call_llm_model(prompt, min(temperature, 1.0))
    
    if not llm_response:
        return {"success": False, "error": "LLM service unavailable", "attempt": attempt}

    # Оптимизированная обработка ответа
    try:
        # Быстрая очистка ответа
        cleaned = llm_response.replace('```json', '').replace('```', '').strip()
        
        # Поиск JSON с оптимизацией
        start_idx = cleaned.find('{')
        end_idx = cleaned.rfind('}')
        
        if start_idx != -1 and end_idx != -1 and end_idx > start_idx:
            json_str = cleaned[start_idx:end_idx+1]
            data = json.loads(json_str)
            
            # Быстрая проверка обязательных полей
            required_fields = {'improved_vacancy_nm', 'improved_experience', 
                             'improved_key_skills', 'improved_locate', 'recommendations'}
            
            if required_fields.issubset(data.keys()):
                return {
                    "success": True,
                    "improved_data": data,
                    "attempt": attempt,
                    "strategy": strategy
                }
                
    except (json.JSONDecodeError, KeyError) as e:
        current_app.logger.warning(f"JSON parse error on attempt {attempt}: {e}")

    return {"success": False, "error": "Failed to parse LLM response", "attempt": attempt}



def improve_resume_with_retry(resume_data: dict, max_attempts: int = None) -> dict:
    """Улучшение резюме с оптимизированными повторными попытками"""
    if max_attempts is None:
        max_attempts = current_app.config.get("MAX_LLM_ATTEMPTS", 3)  # Уменьшено
    
    attempts = []
    
    for attempt in range(1, max_attempts + 1):
        logger.info(f"Attempt {attempt} to improve resume...")
        
        result = improve_resume_with_llm(resume_data, attempt)
        attempts.append(result)
        
        if result["success"]:
            logger.info(f"Success on attempt {attempt}")
            return {
                "success": True,
                "improved_data": result["improved_data"],
                "total_attempts": attempt,
                "all_attempts": attempts,
                "final_attempt": attempt
            }
        
        # Уменьшена задержка между попытками
        if attempt < max_attempts:  # Не ждем после последней попытки
            time.sleep(1)
    
    logger.warning(f"All {max_attempts} attempts failed")
    return {
        "success": False,
        "error": f"All {max_attempts} attempts failed",
        "total_attempts": max_attempts,
        "all_attempts": attempts
    }


def extract_years_from_experience(experience: str) -> int:
    """Оптимизированное извлечение лет опыта с кэшированием"""
    if not experience:
        return 0
    
    # Используем кэш для повторяющихся запросов
    cache_key = experience.lower().strip()
    if cache_key in _experience_cache:
        return _experience_cache[cache_key]
        
    experience_lower = cache_key
    
    # Быстрый поиск чисел
    numbers = re.findall(r'\d+', experience_lower)
    if numbers:
        result = int(numbers[0])
        _experience_cache[cache_key] = result
        return result
    
    # Оптимизированные проверки ключевых слов
    keyword_mapping = {
        '0': 0,'нет': 0, 'без': 0, 'no': 0, 'не было': 0, 'без опыта': 0, 
        'стажер': 0, 'intern': 0, 'менее года': 0, 'меньше года': 0,
        'полгода': 0, '0.5': 0, 'год': 1, '1 год': 1, '1-2': 1,
        '2 года': 2, '2-3': 2, '1-3': 2, '3 года': 3, '3-4': 3,
        '2-4': 3, '4 года': 4, '4-5': 4, '3-5': 4, '5 лет': 5,
        '5-6': 5, '4-6': 5, '6 лет': 6, '6-7': 6, '5-7': 6,
        '7 лет': 7, '7-8': 7, '6-8': 7, '8 лет': 8, '8-9': 8,
        '7-9': 8, '9 лет': 9, '9-10': 9, '8-10': 9, '10+': 10,
        'более 10': 10, 'свыше 10': 10
    }
    
    for keyword, years in keyword_mapping.items():
        if keyword in experience_lower:
            _experience_cache[cache_key] = years
            return years
    
    result = 3  # Значение по умолчанию
    _experience_cache[cache_key] = result
    return result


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


def normalize_skills(skills_input) -> list[str]:
    """Оптимизированная нормализация навыков с кэшированием"""
    if not skills_input:
        return []
    
    # Кэширование для одинаковых входных данных
    cache_key = str(skills_input)
    if cache_key in _skills_cache:
        return _skills_cache[cache_key]
    
    if isinstance(skills_input, list):
        result = [str(skill).strip() for skill in skills_input if str(skill).strip()]
    elif isinstance(skills_input, str):
        result = [skill.strip() for skill in skills_input.split(",") if skill.strip()]
    else:
        result = []
    
    _skills_cache[cache_key] = result
    return result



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
            timeout=15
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
    """Оптимизированное улучшение с проверкой зарплаты"""
    if max_attempts is None:
        max_attempts = current_app.config.get("MAX_LLM_ATTEMPTS", 3)  # Уменьшено
    
    attempts = []
    best_improvement = None
    best_salary_improvement = 0
    
    # Получаем исходную зарплату один раз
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
        logger.info(f"Attempt {attempt} with salary check...")
        
        result = improve_resume_with_llm(original_resume, attempt)
        attempts.append(result)
        
        if result["success"]:
            # Быстрая проверка зарплаты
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
                
                logger.info(f"Attempt {attempt}: +{salary_improvement:.0f}")
                
                # Обновляем лучшее улучшение
                if salary_improvement > best_salary_improvement:
                    best_salary_improvement = salary_improvement
                    best_improvement = {
                        "improved_data": result["improved_data"],
                        "improved_salary": improved_salary,
                        "salary_improvement": salary_improvement,
                        "attempt": attempt
                    }
                
                # Быстрый выход при хорошем результате
                if salary_improvement > 5000:  # Снижен порог
                    logger.info(f"Good improvement on attempt {attempt}")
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
        
        # Уменьшена задержка
        if attempt < max_attempts:
            time.sleep(1)
    
    # Быстрая обработка результатов
    if best_improvement and best_salary_improvement > 0:
        logger.info(f"Best improvement: +{best_salary_improvement:.0f}")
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
        logger.info("Resume improved but salary unchanged")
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
        logger.warning(f"All {max_attempts} attempts failed")
        return {
            "success": False,
            "error": f"All {max_attempts} attempts failed",
            "total_attempts": max_attempts,
            "all_attempts": attempts
        }



if __name__ == "__main__":
    create_tables()
    app.run(host="0.0.0.0", port=5001)