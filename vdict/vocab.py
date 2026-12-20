"""DashScope 定制热词（speech-biasing）列表管理。

fun-asr-realtime / paraformer 系实时模型不支持请求内联热词，需要先创建
词表拿到 vocabulary_id，识别时在 run-task parameters 里引用；词表与识别
必须同账号、同 target_model。创建/更新接口文档：
https://help.aliyun.com/zh/model-studio/improve-asr-accuracy
"""
from __future__ import annotations

import httpx

CUSTOMIZATION_URL = "https://dashscope.aliyuncs.com/api/v1/services/audio/asr/customization"


class VocabularyError(RuntimeError):
    pass


def _payload(action, target_model, prefix="vdict", vocabulary=None, vocabulary_id=None):
    body = {"model": "speech-biasing", "input": {"action": action, "target_model": target_model, "prefix": prefix}}
    if vocabulary is not None:
        body["input"]["vocabulary"] = [{"text": t, "weight": int(w)} for t, w in vocabulary]
    if vocabulary_id is not None:
        body["input"]["vocabulary_id"] = vocabulary_id
    return body


def request(key: str, body: dict, timeout=15.0) -> dict:
    with httpx.Client(timeout=timeout) as client:
        response = client.post(CUSTOMIZATION_URL, headers={"Authorization": "Bearer " + key}, json=body)
    data = response.json() if response.content else {}
    if response.status_code != 200 or data.get("output", {}).get("error_message"):
        raise VocabularyError(f"热词接口失败({response.status_code})：{str(data.get('output', {}).get('error_message') or data)[:200]}")
    return data.get("output", {})


def create(key: str, target_model: str, vocabulary, prefix="vdict") -> str:
    out = request(key, _payload("create_vocabulary", target_model, prefix, vocabulary))
    vid = out.get("vocabulary_id")
    if not vid:
        raise VocabularyError("创建热词列表未返回 vocabulary_id：" + str(out)[:200])
    return vid


def update(key: str, target_model: str, vocabulary_id: str, vocabulary, prefix="vdict") -> dict:
    return request(key, _payload("update_vocabulary", target_model, prefix, vocabulary, vocabulary_id))


def query(key: str, target_model: str, vocabulary_id: str, prefix="vdict") -> dict:
    return request(key, _payload("query_vocabulary", target_model, prefix, None, vocabulary_id))


def find(key: str, target_model: str, prefix="vdict") -> dict | None:
    """列出该 target_model 下的现有词表，返回 {id, vocabulary} 或 None。

    列表接口不回显 prefix，但 vocabulary_id 形如 vocab-<prefix>-…，按 ID 包含
    prefix 判定归属；同 prefix 多条时取最新一条。
    """
    out = request(key, _payload("list_vocabulary", target_model, prefix))
    items = out.get("vocabulary_list") or []
    mine = [i for i in items if prefix in str(i.get("vocabulary_id", ""))]
    if not mine:
        return None
    vid = mine[-1]["vocabulary_id"]
    detail = query(key, target_model, vid, prefix)
    return {"id": vid, "vocabulary": detail.get("vocabulary")}


def delete(key: str, target_model: str, vocabulary_id: str, prefix="vdict") -> dict:
    return request(key, _payload("delete_vocabulary", target_model, prefix, None, vocabulary_id))
