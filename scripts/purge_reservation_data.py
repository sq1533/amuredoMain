# -*- coding: utf-8 -*-
"""예약 시스템 데이터 정리 스크립트.

삭제 대상
- Realtime DB: booking, schedule
- Firestore: fitting_reviews

사용법
    python scripts/purge_reservation_data.py                # 미리보기(건수만 출력)
    python scripts/purge_reservation_data.py --confirm      # 실제 삭제
    python scripts/purge_reservation_data.py --confirm --backup out.json
"""
import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import firebase_admin
from firebase_admin import credentials, db as rtdb, firestore

CRED_PATH = os.path.join(ROOT, "database", "firebase.json")
CONFIG_PATH = os.path.join(ROOT, "database", "firebase_config.json")

RTDB_NODES = ["booking", "schedule"]
FIRESTORE_COLLECTIONS = ["fitting_reviews"]


def init_firebase():
    if not firebase_admin._apps:
        options = {}
        if os.path.exists(CONFIG_PATH):
            with open(CONFIG_PATH, encoding="utf-8") as f:
                options = json.load(f)
        firebase_admin.initialize_app(credentials.Certificate(CRED_PATH), options)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--confirm", action="store_true", help="실제로 삭제합니다.")
    parser.add_argument("--backup", help="삭제 전 백업 JSON 경로")
    args = parser.parse_args()

    init_firebase()
    db_fs = firestore.client()

    snapshot = {"rtdb": {}, "firestore": {}}
    for node in RTDB_NODES:
        data = rtdb.reference(node).get()
        snapshot["rtdb"][node] = data or {}
        count = len(data) if isinstance(data, dict) else 0
        print(f"[RTDB] {node}: {count}건")

    for coll in FIRESTORE_COLLECTIONS:
        docs = list(db_fs.collection(coll).stream())
        snapshot["firestore"][coll] = [{"id": d.id, "data": d.to_dict()} for d in docs]
        print(f"[Firestore] {coll}: {len(docs)}건")

    if args.backup:
        with open(args.backup, "w", encoding="utf-8") as f:
            json.dump(snapshot, f, ensure_ascii=False, indent=2, default=str)
        print(f"백업 저장: {args.backup}")

    if not args.confirm:
        print("미리보기 모드입니다. 실제 삭제하려면 --confirm 을 붙여 실행하세요.")
        return

    for node in RTDB_NODES:
        rtdb.reference(node).delete()
        print(f"[RTDB] {node} 삭제 완료")

    for coll in FIRESTORE_COLLECTIONS:
        ref = db_fs.collection(coll)
        deleted = 0
        while True:
            batch = db_fs.batch()
            docs = list(ref.limit(400).stream())
            if not docs:
                break
            for doc in docs:
                batch.delete(doc.reference)
            batch.commit()
            deleted += len(docs)
        print(f"[Firestore] {coll} 삭제 완료: {deleted}건")


if __name__ == "__main__":
    main()
