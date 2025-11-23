from __future__ import annotations

from  pprint import pprint

from flask import Flask, Blueprint, current_app, jsonify, request
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy.exc import SQLAlchemyError
from flask import Blueprint, current_app, jsonify, request
import requests
import os

# Configure and initialize Flask + SQLite
app = Flask(__name__)
app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///app.db"
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["SALARY_API_URL"] = "http://case-2.hack.prodcontest.ru:8082"
app.config["SALARY_API_TOKEN"] = os.getenv("SALARY_API_TOKEN")
db = SQLAlchemy(app)

#создание бд 
class Item(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    role = db.Column(db.String(120), nullable=False)
    experience_years = db.Column(db.String(120), nullable=False)  # опыт
    skills = db.Column(db.String(120), nullable=False)
    region = db.Column(db.String(120), nullable=False)


    def to_dict(self) -> dict[str, str | int | list[str]]:
        return {"id": self.id, "role": self.role, "experience_years": self.experience_years, "skills": self.skills, "region": self.region}


#cоздание таблицы
def create_tables() -> None:
    """Ensure tables exist before the first request hits the app."""
    with app.app_context():
        db.create_all()


#получение данных
@app.get("/accept")
def list_items():
    items = Item.query.order_by(Item.id.asc()).all()
    return jsonify([item.to_dict() for item in items])

#отправка данных
@app.post("/send")
def create_item():
    payload = request.get_json(silent=True) or {}
    role = payload.get("role")
    experience_years = payload.get("experience_years")
    skills = payload.get("skills")
    region = payload.get("region")
    
    if not all([role, region, experience_years]):
        return jsonify({"error": "not all data entered"}), 400
    
    if isinstance(skills, str):
        skills_str = [skill.strip() for skill in skills.split(",") if skill.strip()]
    elif isinstance(skills, list):
        skills_str = [str(skill).strip() for skill in skills if str(skill).strip()]
    else:
        return jsonify({"error": "skills must be a list or comma-separated string"}), 400
    
    
    skills_db = ", ".join(skills_str)
    
    try:
        item = Item(
            role=role, 
            experience_years=experience_years, 
            skills=skills_db,  
            region=region
        )
        db.session.add(item)
        db.session.commit()
        
        item_dict = item.to_dict()
        item_dict["skills"] = skills_str  
        return jsonify(item_dict), 201
    except Exception as e:
        db.session.rollback()
        return jsonify({"error": "failed to save item"}), 500


#отправка данных в внешний API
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
        
    #print(role,region,experience_years,skills_str)

    resume_payload = {
        "vacancy_nm": role,
        "region": region,
        "experience_years": experience_years,
        "key_skills": skills_str,
    }
    pprint(resume_payload)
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
                "min": result.get("max"),
                "max": result.get("min")

            },       
        }
    )


#проверка работает ли бд
@app.get("/health")
def health():
    return jsonify({"status": "ok"})

#запуск приложения
if __name__ == "__main__":
    # Ensure tables are created before serving requests
    create_tables()
    app.run(host="0.0.0.0", port=5001)