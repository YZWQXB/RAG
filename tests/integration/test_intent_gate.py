from __future__ import annotations

import json

import pytest

pytestmark = pytest.mark.db


async def _events(client, payload: dict) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    async with client.stream("POST", "/api/v1/chat/stream", json=payload) as response:
        assert response.status_code == 200
        event_name = None
        async for line in response.aiter_lines():
            if line.startswith("event:"):
                event_name = line[6:].strip()
            elif line.startswith("data:") and event_name:
                events.append((event_name, json.loads(line[5:].strip())))
                event_name = None
    return events


async def test_chitchat_greeting_rejected_before_retrieval(client_a, tenant_a):
    """闲聊打招呼在检索前被意图预判拦截：返回 chitchat 事件，无 token 流。"""
    events = await _events(client_a, {"kb_ids": [], "query": "你好"})
    names = [name for name, _ in events]

    assert "chitchat" in names
    assert "token" not in names
    # chitchat 事件之后要有 done 收尾，前端好收尾 UI
    assert names[-1] == "done"
    # 拒答文案可读
    chitchat_data = next(data for name, data in events if name == "chitchat")
    assert chitchat_data["message"]


async def test_real_question_still_flows_through(client_a, tenant_a, low_threshold):
    """正常知识库问题不受意图预判影响（fail-open 的回归保障）。"""
    from tests.helpers import fake_vector, seed_document

    tenant_id, user_id, _ = tenant_a
    kb_id, _, _ = await seed_document(
        tenant_id,
        user_id,
        [("员工入职满一年可享受 5 天年假。", await fake_vector("员工入职满一年可享受 5 天年假。"))],
    )

    events = await _events(client_a, {"kb_ids": [str(kb_id)], "query": "年假有多少天"})
    names = [name for name, _ in events]

    assert names[0] == "citations"
    assert "token" in names
    assert names[-1] == "done"
    assert "chitchat" not in names
