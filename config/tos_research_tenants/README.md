# config/tos_research_tenants/

**연구용** CP-3 tenant 트리. 출하 tenant 가 아니다 — 세션 · cron · 잎 · 지문 핀 어디에서도
쓰이지 않고, 리플레이가 `--tree <이 디렉터리의 트리 경로>` 로 부를 때만 읽힌다.

| | |
|---|---|
| 목록 · 차이 선언 | [TREES.yaml](TREES.yaml) |
| 렌더러 | `scripts/tos/render_research_tenant_trees.py` (`--write` · 인자 없이 = 검사) |
| 게이트 | `tests/tools/test_tos_research_tenant_render.py` |
| 출하 트리 | `config/tos_runtime/cp3-setup-d-{long,short}` — 내용의 출처 |

각 트리는 «출하 트리 + `marketfeed.yaml` 의 `position_context` 블록» 이다. 그 블록이 있어야
점검이 포지션을 시뮬레이션하고, 연구용 체결 모델(다음 봉 · 보수 시나리오)이 돈다. 출하 트리는
고정 구간 중 내용을 바꾸지 않으므로(루트 `CLAUDE.md` 의 Current Development Gates) 사본을 둔다.

`cp3-research-d-baseline-{long,short}` 는 그 위에 **진입 조건만** 다른 기준선이다(사전 등록 §5):
진입 창 ∧ z 임계만 남기고 고변동 · 멈춤 · 되돌림 확인을 뺀다. 청산 · 수량 · 주문 꼴 ·
`fields.yaml` · 씨는 선언 트리와 바이트 같다. 차이는 `TREES.yaml::trees[].edits` 가 선언하고,
`tests/tools/test_tos_research_tenant_render.py` 가 «그 두 파일 · 그 조건만 다르다» 를 잰다.

손으로 고치지 않는다. 출하 트리가 바뀌면 `--write` 로 다시 렌더하고, 그 결과를 커밋한다.

```bash
python scripts/tos/render_research_tenant_trees.py            # 커밋본 == 렌더 인지
python scripts/tos/render_research_tenant_trees.py --write    # 커밋본을 다시 쓴다
python -m tools.tos_cp3.replay --tree config/tos_research_tenants/cp3-research-d-long \
  --symbol <월물> --bars-csv <봉> --next-bar-fill-field close_x100
```
