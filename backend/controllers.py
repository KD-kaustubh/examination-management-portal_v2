from flask import Blueprint, jsonify

main = Blueprint("main", __name__)


@main.get("/health")
def health():
    return jsonify(status="ok")
