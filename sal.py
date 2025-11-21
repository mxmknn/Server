from __future__ import annotations

from flask import Flask, jsonify, request
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy import func  # для суммирования

# Configure and initialize Flask + SQLite
app = Flask(__name__)
app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///app.db"
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
db = SQLAlchemy(app)


class Item(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    role = db.Column(db.String(120), nullable=False)
    experience = db.Column(db.String(120), nullable=False)  # опыт
    skill = db.Column(db.String(120), nullable=False)
    region = db.Column(db.String(120), nullable=False)


    def to_dict(self) -> dict[str, str | int]:
        return {"id": self.id, "role": self.role, "experience": self.experience, "skill": self.skill, "region": self.region}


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
    experience = payload.get("experience")
    skill = payload.get("skill")
    region = payload.get("region")
    if not role or not skill or not region:
        return jsonify({"error": "not all data entered"}), 400
    #if experience is None and not isinstance(experience, int) or experience < 0:
        #return jsonify({"error": "experience must be a number or less than zero experience"}), 400

    item = Item(role=role, experience=experience, skill=skill, region=region)
    db.session.add(item)
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        return jsonify({"error": "failed to save item"}), 500

    return jsonify(item.to_dict()), 201




@app.get("/health")
def health():
    return jsonify({"status": "ok"})


if __name__ == "__main__":
    # Ensure tables are created before serving requests
    create_tables()
    app.run(host="0.0.0.0", port=5000)