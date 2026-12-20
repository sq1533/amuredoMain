"""외부 연동 설정 JSON 로드 헬퍼.

우선순위: 환경변수(JSON 문자열) → database/<파일명>.
운영(Cloud Run)에서는 database/ 디렉터리가 이미지에 포함되지 않으므로
Secret Manager로 주입한 환경변수(AMUREDO_*_JSON)를 사용합니다.
"""
import json
import logging
import os

logger = logging.getLogger(__name__)

DATABASE_DIR = os.path.join(os.path.dirname(__file__), "..", "database")


def load_config_json(filename: str, env_var: str) -> dict:
    raw = (os.getenv(env_var) or "").strip()
    if raw:
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                return data
            logger.error("🔥 %s 환경변수가 JSON 객체가 아닙니다", env_var)
        except Exception as e:
            logger.error("🔥 %s 환경변수 JSON 파싱 실패: %s", env_var, e)

    path = os.path.join(DATABASE_DIR, filename)
    try:
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception as e:
        logger.error("🔥 %s 설정 파일 로드 에러: %s", filename, e)
    return {}
