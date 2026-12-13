"""pytest 공통 설정: 프로젝트 루트를 import 경로에 추가하고 개발 모드로 실행합니다."""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 테스트는 HTTPS 없이 로컬 TestClient로 실행되므로 dev 모드를 사용합니다.
os.environ.setdefault("AMUREDO_ENV", "dev")
