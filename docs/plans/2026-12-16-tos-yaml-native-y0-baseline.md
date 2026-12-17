# TOS YAML 단일화 Y0 — 기준선 기록

상태: 위 계획의 Y0 기록 — 다섯 트리의 결정(정답 575 · 561 · 380 · 474 · 707 구간) · 시드 요구 780 과 첫 세션 제외 · 고정 프레임의 생산 저널 해시 다섯 · `sample_when` 후보 비교(`usable` 과 오늘의 `seed_capacity` 가 고정본·실데이터 양쪽에서 같은 4303 / 7944 / 662). Y1 이 `decision_digest` · `expected_code_digest` · 상주 paper 세션에 닿지 않는다는 조사(§6).

작성 2026-12-16 · 기준 `origin/main` `62f4a830` · 등급 C(측정·증거 기록) · 코드·설정 변경 0.
[YAML 단일화 계획](2026-12-12-tos-yaml-native-futures-strategy-plan.md) §6 의 Y0 를 잰 기록이다.
Y1 의 완료 조건은 **아래 수치가 전부 그대로인 것**이고, 하나라도 달라지면 계획 §8 에 따라 멈춘다.
정답·고정본·기대값을 바꿔 맞추지 않는다.

측정은 `origin/main` 의 분리 워크트리에서 읽기 전용으로 했다. 저장소가 공개이므로 1차 기준선은
커밋된 **합성** 고정본이고(`config/tos_replay_golden.yaml::synthetic`), 호스트 실데이터로 잰 것은
§5 에 봉 수와 해시만 적는다. 원문 산출물은 호스트의
`~/.local/state/kis/yaml-native-y0-20261216/` 에 있다.

표기: **[측정]** 은 명령의 출력, **[소스]** 는 코드·설정에서 읽은 것, **[추론]** 은 판단이다.

## 1. 측정 표 (R7)

| 명령 | 수치 | 로그 |
| --- | --- | --- |
| `python -m tools.tos_cp3.replay --golden check` | 트리 5/5 `ok`, 45.1 s | `golden-check.log` |
| 위 명령의 트리별 결정 구간 | long 575 · short 561 · 005930 380 · 000660 474 · 005380 707 | `golden-check.log` |
| 고정본 프레임의 생산 저널 (§4 의 다섯 해시) | 발행 5330 · 5330 · 4940 · 4940 · 4940, 생략 **0** | `baseline.json` |
| 시드 표본 수 (고정본 전 구간) | 다섯 트리 모두 **4303** (`331 봉/세션 × 13 세션`) | `baseline.json` |
| 시드 요구 | **780** 봉 (`vol_window_bars`), 첫 세션 제외 | `baseline.json` |
| 호스트 실데이터 프레임 (§5) | 005930·005380 9130 발행 / 생략 0, A05610 822 발행 / 생략 0 | `baseline-real.log` |

`golden check` 는 45 초, 저널 측정은 5 트리 합쳐 약 1 분이다. 호스트 동시 부하 없이 쟀다
(`pgrep -af pytest` 0 건 · available 17.4 GB · swap free 5.4 GB, 2026-12-16 04:4x KST) [측정].

## 2. 다섯 트리의 결정 — 커밋된 정답

고정본 14 세션 중 첫 세션은 생산자의 입장 오프셋이 먹으므로 결정은 13 세션에서 난다 [소스].

| 트리 | 종목/월물 | 구간 수 | 결정 분해 (`kind` / `rule_id`) | 정답 sha256 |
| --- | --- | --- | --- | --- |
| `cp3-setup-d-long` | A05610 | 575 | NO_ACTION/R0 279 · FLAT/R2-EXIT-VWAP-REVERTED 241 · ACTION/R1-ENTRY-LONG 36 · FLAT/R3-EXIT-EOD 19 | `f50a94a7…9141a9d` |
| `cp3-setup-d-short` | A05610 | 561 | NO_ACTION/R0 272 · FLAT/R2 241 · ACTION/R1-ENTRY-SHORT 29 · FLAT/R3 19 | `08b0b3c7…9a1c5289` |
| `cp3-setup-d-stock-005930` | 005930 | 380 | ACTION/R4-M2-PROBE-ENTRY-LONG 143 · FLAT/R2 141 · NO_ACTION/R0 57 · ACTION/R1 26 · FLAT/R3 13 | `f39af718…3441a070` |
| `cp3-setup-d-stock-000660` | 000660 | 474 | NO_ACTION/R0 230 · FLAT/R2 211 · FLAT/R3 16 · ACTION/R1 10 · FLAT/R5-EXIT-STOP-LOSS 4 · FLAT/R6-EXIT-TAKE-PROFIT 3 | `e20fd2d7…70bdaa8d` |
| `cp3-setup-d-stock-005380` | 005380 | 707 | NO_ACTION/R0 347 · FLAT/R2-EXIT-RSI-RECOVERED 314 · ACTION/R1-ENTRY-LONG-RSI-WR 30 · FLAT/R3 9 · FLAT/R5-EXIT-TAKE-PROFIT 6 · FLAT/R4-EXIT-STOP-LOSS 1 | `3437258a…1b3b16b5` |

고정본 분봉 sha256: `A05610` `22b010fd…1446f451` · `005930` `e4df6583…5ef38457` ·
`000660` `2499c8ab…858c5690` · `005380` `3c17662f…3d04aed8f` [측정].

## 3. 시드 요구 — 지금 무엇이 정하는가

| 값 | 지금의 출처 | 값 |
| --- | --- | --- |
| 필요한 표본 수 | `config/strategies/futures/setup_d_vwap_reversion.yaml::entry.params.vol_window_bars` → `frame.py::build_seed` | 780 |
| 표본에 드는 봉 | 같은 파일의 `valid_minutes_min` 15 · `no_entry_after_minutes_since_open` 345 → `minute_probe.py::seed_capacity` | 진입창 안 |
| 첫 세션 제외 | `seed_capacity` 의 `date != dates[0]` (생산 쪽은 `replay_admission_offset`) | 적용 |
| 개장 앵커 | 트리 `fields.yaml::session.minutes_since_open` 과 비교·일치 강제 | 선물 08:45 · 주식 09:00 |

그 전략 YAML sha256 `8d6f3d1f…7f76ff67` [측정]. 다섯 생산자 설정이 전부 이 경로를
`strategy_yaml` 로 가리킨다 [소스].

**Y1 의 `sample_when` 후보 비교 [측정].** 생산자가 실제로 스텝하는 봉에서 평가기로 센 값이다.

| 트리 | `seed_capacity` (지금) | `entry_window == true` | `usable == true` | 거부된 봉 |
| --- | --- | --- | --- | --- |
| 다섯 트리 전부 (고정본) | 4303 | 4303 | 4303 | 0 |
| 005930 · 005380 (실데이터 25 세션) | 7944 | 7944 | 7944 | 0 |
| long A05610 (실데이터 3 세션) | 662 | 662 | 662 | 0 |

**결론 [추론]:** 계획 §4.1 이 예로 든 `sample_when: usable` 은 고정본과 실데이터 양쪽에서
오늘의 `seed_capacity` 와 **같은 수**를 낸다. `usable` 은 `all(entry_window, atr_pos, close_pos)`
이고, 첫 세션(= 입장 오프셋)이 ATR 웜업을 모두 먹으므로 스텝되는 봉에서는 `atr_pos` · `close_pos`
가 항상 참이다. 따라서 `usable` 이 `vol_ref` 가 실제로 표본을 받는 관문이면서도 오늘의 수치를
바꾸지 않는다 — Y1 은 이 이름을 쓴다.

## 4. 고정 프레임의 생산 저널 해시

`produce_bars_declarative` → `replay.journal_bytes` 의 바이트를 해시했다. Y1 뒤 같아야 한다.

| 트리 | `fields.yaml` sha256 | 발행 | 생략 | 저널 바이트 | 저널 sha256 |
| --- | --- | --- | --- | --- | --- |
| `cp3-setup-d-long` | `a747494c…a970cd9` | 5330 | 0 | 2 199 436 | `3ee76ffa…c4827f776` |
| `cp3-setup-d-short` | `a747494c…a970cd9` | 5330 | 0 | 2 199 436 | `3ee76ffa…c4827f776` |
| `cp3-setup-d-stock-005930` | `9895e237…778a62b4` | 4940 | 0 | 2 108 613 | `1bba1931…35e94cd78` |
| `cp3-setup-d-stock-000660` | `415eeefa…6dd62c00b` | 4940 | 0 | 2 130 130 | `46ea9ced…9fcd1f5a7d` |
| `cp3-setup-d-stock-005380` | `72f2345e…f35146934f` | 4940 | 0 | 1 999 949 | `c778657c…011a6c33c` |

LONG 과 SHORT 는 `fields.yaml` 이 바이트 동일하고 같은 월물 고정본을 쓰므로 저널도 같다 —
방향은 DSL 쪽에서 갈린다 [추론]. **고정본에서는 생략 봉이 0 이다**: 생략 관문
(`atr <= 0` · `vwap <= 0` · `close <= 0`)은 합성 고정본으로 한 번도 발화하지 않으므로, Y1 의
「생략 봉 동일」은 고정본에서 `0 = 0` 이고 실제 발화는 §5 의 실데이터에서도 0 이다 [측정].

트리 다섯의 공개 필드 집합: 선물·005930·000660 은 15 개
(`open_x100` `high_x100` `low_x100` `close_x100` `volume` `session_token` `vwap_x100`
`atr14_x100` `z_x1000` `hi_vol` `stall_ok` `reversal_ok` `entry_window` `vwap_reverted` `eod`),
005380 은 13 개(`z_x1000` · `hi_vol` · `stall_ok` · `reversal_ok` · `vwap_reverted` 대신
`rsi_oversold` · `wr_oversold` · `rsi_recovered`) [측정]. **`vol_ref` 는 어느 트리에서도 공개
필드가 아니고 어떤 공개 필드의 입력도 아니다** — 005380 에서 그 선언을 빼도 저널은 바뀌지 않는다
[소스].

## 5. 호스트 실데이터 프레임 (해시와 봉 수만)

`data/market` 은 gitignored 다. 아래는 커밋되지 않는 프레임에서 잰 수치고, 가격은 적지 않는다.

| 트리 · 종목 | 구간 | 적재 → 밀도 통과 | 세션 | 발행 | 생략 | 시드 표본 | 저널 sha256 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 005930 | 2026-09-01..10-08 | 9511 → 9511 | 25 | 9130 | 0 | 7944 | `3fbb1f34…f655236e` |
| 005380 | 2026-09-01..10-08 | 9511 → 9511 | 25 | 9130 | 0 | 7944 | `41b535c9…3a3ed0cb7` |
| long A05610 | 2026-09-01..10-08 | 2950 → 1233 | 3 | 822 | 0 | 662 | `dd0da0a3…6471e5c89` |

A05610 은 그 구간에 월물이 겹쳐 밀도 게이트가 세션 대부분을 버린다(2950 → 1233) — 이 기록의
목적은 월물 계보가 아니라 **Y1 전후 같은 명령이 같은 해시를 내는지**이므로 그대로 둔다 [추론].

## 6. Y1 이 건드리지 않는 고정·세대·핀

조사 결과다. Y1 은 `fields.yaml` 에 `seed` 블록을 더하고 RSI/%R 트리의 미사용 `vol_ref` 를 빼지만,
지속 잎을 다시 낳게 하지 않는다.

| 장치 | 무엇을 재는가 | `fields.yaml` 이 들어가는가 |
| --- | --- | --- |
| `decision_generations.yaml::decision_digest` | 파싱된 **결정 계약**: `strategies/*.strategy.yaml` 의 커널 정본 digest + 파싱된 `strategy_bindings.yaml` + 파싱된 `engine.yaml` (`tos/runtime/tests/compose/test_tenant_decision_generation.py::decision_digest`) | **아니오** [소스] |
| `release.yaml::expected_code_digest` | `tos` · `tos_runtime` 패키지 루트 아래 `*.py` 의 바이트 (`tos_runtime/operations/dependency_admission.py::observe_source_tree_digest`) | **아니오** — Y1 은 `shared/` · `tools/` 만 건드린다 [소스] |
| `release.yaml::expected_dependency_set_digest` | 설치된 배포판 집합 · 파이썬 · sqlite 버전 | 아니오 [소스] |
| 부팅의 `EngineReplayDiverged` | 기록된 결정 원장을 **오늘의 전략**으로 다시 도출 | 간접 — 공개 필드 집합이 바뀌면 바뀐다. Y1 은 다섯 트리 모두 공개 집합을 그대로 둔다(§4) [추론] |
| `tos/runtime/tests/compose/test_tenant_tree_*.py` | 트리 사이 파일별 차이 키 경로 | 예 — `seed` 블록을 모든 트리에 **같은 값**으로 넣으면 차이 집합이 늘지 않는다 [소스] |

- 운영 구간 고정은 `~/.config/kis-probes/tos-session-ref` 의 `6ea4b9ab99f4…`(2026-12-11 18:23 설정)
  이다. 그 파일이 있는 동안 다섯 tenant 세션은 `origin/main` 이 아니라 그 sha 에서 뜬다
  (`run-cp3-tenant-daily.sh::resolve_session_ref`) — **Y1 이 main 에 머지돼도 고정이 그대로면
  tenant 세션에 닿지 않는다** [소스].
- 상주 paper 세션(`tos-paper-session.sh`, 매일 08:45)은 그날의 `origin/main` 분리 워크트리에서
  뜨고 `config/tos_runtime/paper/` 를 쓴다. 그 트리에는 `fields.yaml` 이 없고 CP-3 선언형
  생산자를 돌리지 않는다. 그 세션이 보는 핀은 `paper/release.yaml` 의 코드·의존성 digest 둘뿐이고,
  위 표대로 Y1 은 그 둘을 바꾸지 않는다 — **다음 날 그 세션에 닿는 것은 없다** [소스].
- 결정 계약이 바뀌지 않으므로 런북 `docs/runbooks/tos-paper-boot.md` §7.2-f-1 의 새 잎 절차는
  Y1 에 **필요하지 않다** [추론]. 반대로 Y1 이 어떤 트리의 공개 필드 집합이나 `strategies/` ·
  `strategy_bindings.yaml` · `engine.yaml` 을 건드리게 되면 그 절차가 먼저다.

## 7. 재현

```bash
git worktree add --detach <wt> 62f4a830 && cd <wt>
python -m tools.tos_cp3.replay --golden check
python -m tools.tos_cp3.replay --golden check --only cp3-setup-d-stock-005380   # 트리 하나만
```

§3 · §4 의 저널 해시와 표본 수는 `replay` 의 공개 함수
(`tenant_facts` · `load_bars_csv` · `open_anchor` · `journal_bytes`)와 `produce_bars_declarative`
를 그대로 부르는 호스트 스크립트로 쟀다. 저장소에 새 도구를 더하지 않았다 — Y1 PR 이 같은
수치를 시험으로 고정한다.
