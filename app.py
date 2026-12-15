import json
import os
from pathlib import Path
from flask import Flask, request, jsonify, send_from_directory
from google import genai
from flask_cors import CORS
CORS(app, resources={r"/*": {"origins": "*"}})

@app.after_request
def add_cors_headers(response):
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return response
app = Flask(__name__, static_folder=".", static_url_path="")

DICT_PATH = Path(__file__).with_name("python_2026_dictionary.json")
PYTHON_DICT = json.loads(DICT_PATH.read_text(encoding="utf-8")) if DICT_PATH.exists() else {}

client = genai.Client(api_key=os.environ.get("GEMINI_API_KEY"))

BASE_SYSTEM_PROMPT = """
You are CodeCalc Studio's Python & Style Engine.
Combine the provided 2026 Python Dictionary rules with smart, safe Python generation:
1. Never use eval(), exec(), or unsafe shell commands.
2. Generate clean, valid Python code matching the selected mode ('pro2026' -> '2026 Pro Standard' or 'classic' -> 'Classic Simple').
3. In 'review', clearly compare how a normal/beginner approach vs a professional approach handles this input, referencing the 2026 Python Dictionary rules.
Respond ONLY with valid JSON: {"code": "...", "review": "..."}.
"""

@app.route("/")
def home():
    return send_from_directory(".", "index.html")

@app.route("/api/dictionary", methods=["GET"])
def get_dictionary():
    return jsonify(PYTHON_DICT)

@app.route("/api/generate", methods=["POST"])
def generate():
    data = request.get_json(silent=True) or {}
    prompt = (data.get("prompt") or "").strip()
    mode = data.get("mode") or "pro2026"

    if not prompt:
        return jsonify({"error": "Prompt cannot be empty"}), 400

    mode_key = "pro2026" if mode == "pro2026" else "classic"
    dict_context = {
        "selected_standard": PYTHON_DICT.get("standards", {}).get(mode_key, {}),
        "patterns": PYTHON_DICT.get("patterns", {})
    }

    try:
        response = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=(
                f"Mode: {mode_key}\n"
                f"User Input:\n{prompt}\n\n"
                f"2026 Python Dictionary Context:\n{json.dumps(dict_context, ensure_ascii=False, indent=2)}"
            ),
            config={
                "system_instruction": BASE_SYSTEM_PROMPT,
                "response_mime_type": "application/json",
            },
        )
        parsed = json.loads(response.text)
        return jsonify({
            "code": parsed.get("code", ""),
            "review": parsed.get("review", ""),
            "dictionary_version": PYTHON_DICT.get("version", "2026.1")
        })
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
