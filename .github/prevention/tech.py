"""Guard ordinary Python socket use in the reviewed offline probes."""
import sys
import json
import ast
import asyncio
import glob
import os
from pathlib import Path
import re
import time
from types import SimpleNamespace as NS
import uuid
from unittest.mock import AsyncMock


def offline(event, args):
    if event in {'socket.connect', 'socket.bind', 'socket.sendto', 'socket.sendmsg',
                 'socket.getaddrinfo', 'socket.gethostbyname', 'socket.gethostbyaddr'}:
        raise PermissionError('offline source probe')


sys.addaudithook(offline)
mutant = sys.argv[1] == 'mutant'


def extract(path, names, owner=None, **bindings):
    tree = ast.parse(Path(path).read_text())
    if owner:
        tree, = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == owner]
    body = []
    for name in names.split():
        node, = [n for n in tree.body if getattr(n, 'name', None) == name or
                 (isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == name)]
        if hasattr(node, 'decorator_list'):
            node.decorator_list = []
        body.append(node)
    scope = dict(os=os, re=re, json=json, glob=glob, time=time, uuid=uuid, **bindings)
    code = ast.unparse(ast.Module(body=body, type_ignores=[]))
    exec('from __future__ import annotations\n' + code, scope)
    return NS(**scope)


def tech():
    client = 'app/tavily/client.py'
    lookup = extract(client, '_EXPLICIT_LOOKUP is_explicit_public_lookup').is_explicit_public_lookup
    search = extract(client, 'search', 'TavilySearchClient', redact_search_query=lambda q:q,
                     OFFICIAL_ANDROID_DOMAINS=(), SearchSource=lambda *a:NS(title=a[0],url=a[1],content=a[2]),
                     SearchAnswer=lambda *a:NS(answer=a[0],sources=a[1],latency_ms=a[2])).search
    start = extract('app/orchestrator.py', 'start', 'TechCompanion', INTENT_CONFIG={'test':{}},
                    CompanionSession=NS, is_explicit_public_lookup=lookup).start
    def session(payload):
        async def query(text):
            return await search(NS(client=NS(search=AsyncMock(return_value=payload))), text)
        app = NS(intent_router=NS(classify=AsyncMock(return_value=NS(intent='test'))), sessions={},
                 public_search=NS(search=query), _apply_risk_gate=lambda _:False, _response=lambda s:s)
        return asyncio.run(start(app, 'Find official Android documentation'))
    content = 'Use Settings'
    good = session(dict(results=[] if mutant else [dict(title='Guide', url='https://android.com/', content=content)]))
    empty = session(dict(results=[]))
    from collections import namedtuple
    fallback = 'app/holo/fallback.py'
    plan = extract(fallback, 'INCREASE_TEXT_SIZE_PLAN',
                   PlannedStep=namedtuple('Step','kind target instruction')).INCREASE_TEXT_SIZE_PLAN
    done = namedtuple('DoneAction','summary')
    action_for = extract(fallback, 'action_for', 'DeterministicHoloFallback',
                         INCREASE_TEXT_SIZE_PLAN=plan, DoneAction=done).action_for
    async def fallback_step(image, index):
        return await action_for(NS(), image, index)
    plan_next = extract('app/orchestrator.py', '_plan_next', 'TechCompanion', DoneAction=done)._plan_next
    visual = NS(next_step=AsyncMock(side_effect=ValueError('empty image')))
    session_stub = NS(visual=visual, screenshot=b'', fallback_index=len(plan)-1)
    asyncio.run(plan_next(NS(screen_observer=None, fallback=NS(action_for=fallback_step)), session_stub))
    return dict(empty_screen_not_complete=session_stub.status != 'complete',
                sourced_answer=good.status == 'complete' and content in good.instruction and bool(good.search_sources),
                empty_not_complete=empty.status != 'complete')


result = tech()
print(json.dumps(result, allow_nan=False))
