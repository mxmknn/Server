from __future__ import annotations

from flask import Flask, jsonify, request
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy.exc import SQLAlchemyError
from flask import Blueprint, current_app, jsonify, request
import requests
import os

# Configure and initialize Flask + SQLite
app = Flask(__name__)
app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///app.db"
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["SALARY_API_URL"] = os.getenv("SALARY_API_URL")
app.config["SALARY_API_TOKEN"] = os.getenv("SALARY_API_TOKEN")
db = SQLAlchemy(app)


class Item(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    role = db.Column(db.String(120), nullable=False)
    experience_years = db.Column(db.String(120), nullable=False)  # опыт
    skills = db.Column(db.String(120), nullable=False)
    region = db.Column(db.String(120), nullable=False)


    def to_dict(self) -> dict[str, str | int]:
        return {"id": self.id, "role": self.role, "experience_years": self.experience_years, "skills": self.skills, "region": self.region}


def create_tables() -> None:
    """Ensure tables exist before the first request hits the app."""
    with app.app_context():
        db.create_all()


@app.get("/accept")
def list_items():
    items = Item.query.order_by(Item.id.asc()).all()
    return jsonify([item.to_dict() for item in items])


@app.post("/send")
def create_item():
    payload = request.get_json(silent=True) or {}
    role = payload.get("role")
    experience_years = payload.get("experience_years")
    skills = payload.get("skills")
    region = payload.get("region")
    if not role or not skills or not region or not experience_years:
        return jsonify({"error": "not all data entered"}), 400
    #if experience is None and not isinstance(experience, int) or experience < 0:
        #return jsonify({"error": "experience must be a number or less than zero experience"}), 400

    item = Item(role=role, experience_years=experience_years, skills=skills, region=region)
    db.session.add(item)
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        return jsonify({"error": "failed to save item"}), 500

    return jsonify(item.to_dict()), 201

@app.post("/salary-range")
def salary_range():
    
    payload = request.get_json(silent=True) or {}
    role = payload.get("role")
    region = payload.get("region")
    experience_years = payload.get("experience_years")
    skills = payload.get("skills", [])

    if not role or  not experience_years  or not region :
        return jsonify({"error": "role, experience_years and region are required"}), 400

    if isinstance(skills, str):
        skills_list = [skill.strip() for skill in skills.split(",") if skill.strip()]
    elif isinstance(skills, list):
        skills_list = [str(skill).strip() for skill in skills if str(skill).strip()]
    else:
        return jsonify({"error": "skills must be a list or comma-separated string"}), 400

    api_url = current_app.config.get("SALARY_API_URL")#Проверяется наличие URL внешнего API в конфигурации приложения
    if not api_url:
        return jsonify({"error": "external salary API is not configured"}), 503

    resume_payload = {
        "role": role,
        "region": region,
        "experience_years": experience_years,
        "skills": skills_list,
    }
    headers = {}
    token = current_app.config.get("SALARY_API_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"  # пример добавления токена

    try:
        response = requests.post(api_url, json=resume_payload, headers=headers, timeout=5)#*
        response.raise_for_status()
    except requests.HTTPError as exc:
        current_app.logger.warning("salary API returned error: %s", exc)
        return jsonify({"error": "salary API error", "details": str(exc)}), 502
    except requests.RequestException as exc:
        current_app.logger.exception("salary API unreachable: %s", exc)
        return jsonify({"error": "salary API unreachable"}), 502

    try:
        result = response.json()#коректен ли запрос
    except ValueError:
        current_app.logger.error("salary API returned non-JSON payload")
        return jsonify({"error": "salary API returned invalid data"}), 502

    return jsonify(
        {
            #"resume": resume_payload,
            "salary_range": {
                "min": result.get("min_salary"),
                "max": result.get("max_salary"),
            },
            #recommendations": result.get("recommendations", []),#Рекомендациями из внешнего API
            "raw_response": result,
        }
    )



@app.get("/health")
def health():
    return jsonify({"status": "ok"})


if __name__ == "__main__":
    # Ensure tables are created before serving requests
    create_tables()
    app.run(host="0.0.0.0", port=5000)