# TOS 선물 두 트리 무전송 측정 메모 (A6)

상태: A6 측정 기록 — 선물 LONG·SHORT의 날짜별 봉·진입·청산·전송과 정지 사유, 진입 차단 비교식, #1212 대응 및 잔여 막힘.

`cp3-setup-d-long`과 `cp3-setup-d-short`(전송 방식 SYNTHETIC)의 날짜별 봉·규칙 발화·정지·전송을 재고,
막힘을 [#1212](https://github.com/kakao-harris-lee/kis_unified_sts/issues/1212)의 항목과 연결한다.
2026-11-25~30에 낸 봉 문서 중 존재하는 25·26·27·30일 네 날짜를 2026-11-30 19:09 KST 기준으로 읽었다.

## 명령과 집계 기준

```bash
sts tos day --from 2026-11-25 --to 2026-11-30 --json
for side in long short; do
  for date in 20261125 20261126 20261127 20261130; do
    sts tos inspect "${side}-${date}" --json
  done
done
```

낸 봉 문서 `long-<날짜>.json`, `short-<날짜>.json`의 `summary`와 `evidence`를 같은 세션의 `inspect`
출력과 대조했다. 제안·전송 수는 `day`의 `decisions`에서 확인했다. 별도 로그 파일은 만들지 않았다.
봉 수는 `원시 봉 / 규칙 집계 대상 봉`, 진입은 각 tenant의 `R1-ENTRY-*`, 청산은 `R2+R3` 발화다.
발화 수는 결정 기준, 제안 수는 `Proposal` outcome 기준이므로 `TIME_NOT_ADMITTED`는 제안에 세지 않는다.

## 1. tenant · 날짜별 봉, 발화, 전송

| tenant | 날짜 | 봉(원시/집계) | 진입 | 청산(R2+R3) | 제안 | 전송 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| LONG | 11-25 | 410/408 | 1 | 17+20=37 | 37 | 0 |
| LONG | 11-26 | 410/408 | 1 | 17+20=37 | 37 | 0 |
| LONG | 11-27 | 110/107 | 0 | 0+20=20 | 19 | 0 |
| LONG | 11-30 | 410/408 | 0 | 9+20=29 | 28 | 0 |
| LONG | 합계 | 1340/1331 | 2 | 123 | 121 | 0 |
| SHORT | 11-25 | 410/408 | 0 | 17+20=37 | 36 | 0 |
| SHORT | 11-26 | 410/408 | 12 | 17+20=37 | 48 | 0 |
| SHORT | 11-27 | 107/105 | 0 | 0+20=20 | 19 | 0 |
| SHORT | 11-30 | 410/408 | 8 | 9+20=29 | 36 | 0 |
| SHORT | 합계 | 1337/1329 | 20 | 123 | 139 | 0 |

## 2. 제안이 멎은 단계와 원인

건수의 괄호는 11-25·26·27·30일 순의 날짜별 건수다. `halt_detail`은 조합별 원문 하나를 발췌했고,
긴 문장은 원문 앞부분만 150자 이내로 잘랐다.

| tenant | halt_step / halt_reason | 건수 | 대표 `halt_detail` | 분류 | #1212 항목 |
| --- | --- | ---: | --- | --- | --- |
| LONG | `INDEPENDENT_APPROVAL` / `STAGE_UNKNOWN` | 2 (1·1·0·0) | no independent approval decision is available for this proposal — UNKNOWN is restrictive, never an assumed grant | (다) | 1–4, SYNTHETIC 상시 승인(#1211) 켜기 |
| LONG | `CANDIDATE_COMMAND_CONSTRUCTION` / `STAGE_DENIED` | 119 (36·36·19·28) | quantity_basis 'ZERO_POSITION' closes a position but no held position was observed — an unknown held position is a no-send, never an assumed size | (라) | 1–5, 특히 5의 F4 `position_context` |
| SHORT | `VENUE_ADMISSIBILITY_DECISION` / `STAGE_UNKNOWN` | 20 (0·12·0·8) | venue admissibility is UNKNOWN — restrictive (ADR-002-019 §8:245) | (나) | 5의 F3 SHORT 밴드 설정, 이후 1–4 승인 |
| SHORT | `CANDIDATE_COMMAND_CONSTRUCTION` / `STAGE_DENIED` | 119 (36·36·19·28) | quantity_basis 'ZERO_POSITION' closes a position but no held position was observed — an unknown held position is a no-send, never an assumed size | (라) | 1–5, 특히 5의 F4 `position_context` |

설정 근거는 다음과 같다.

- LONG의 `venue_constraint_policy.yaml`에는 `_runtime.band_source.kind: producer_journal`가 있지만 SHORT에는
  `_runtime.band_source`가 없다. LONG 진입 2건이 venue를 지나 승인에서 멈춘 것과 대조된다.
- 양쪽 `authority.yaml`에는 `standing_approval_max_uses_per_action`가 없고, `marketfeed.yaml`에는
  `position_context`가 없다. 각각 #1212의 4와 5-F4가 대응한다.
- 청산 거절은 진입이 전송되지 않아 보유가 없었던 결과다. F4는 보유 문맥을 공급하지만, 선행 진입 전송을
  대신 만들지는 않는다.

## 3. 진입을 가장 많이 막은 비교식 상위 셋

네 날짜의 `inspect` 요약을 합산했다. 거짓 비율의 분모는 tenant의 규칙 집계 대상 봉 전체이며, 거짓은
진입 규칙이 발화하지 않은 봉에서만 발생한다.

| tenant | 비교식 | 거짓 봉/전체 | 거짓 비율 |
| --- | --- | ---: | ---: |
| LONG | `reversal_ok EQ true` | 1309/1331 | 98.35% |
| LONG | `stall_ok EQ true` | 1236/1331 | 92.86% |
| LONG | `hi_vol EQ true` | 1193/1331 | 89.63% |
| SHORT | `reversal_ok EQ true` | 1307/1329 | 98.34% |
| SHORT | `stall_ok EQ true` | 1234/1329 | 92.85% |
| SHORT | `hi_vol EQ true` | 1191/1329 | 89.62% |

이 막힘은 (가) 진입 조건이 참인 봉이 없는 경우이며, 직접 푸는 #1212 항목은 없다. LONG은 11-27·30,
SHORT은 11-25·27에 진입 발화가 0건이다.

## 결론

#1212의 1–6이 모두 정상 적용된다는 전제에서는 관측된 LONG 진입 2건의 (다), SHORT 진입 20건의 (나)와
후속 (다)가 해소돼 전송 경로가 열리고, 후속 청산의 (라)도 실제 보유와 `position_context`로 풀 수 있다.
그러나 진입 0건이었던 LONG 11-27·30과 SHORT 11-25·27에는 (가)가 남아 승인·밴드·보유 문맥을 모두
켜도 그 날의 전송은 0이다. 구간 2에 선물을 넣을지는 운영자가 정한다.

## 확인하지 못한 것

- 읽기 전용 작업이므로 #1212 적용 후 SHORT venue 판정, 승인 통과, 합성 전송·체결·청산을 실행 확인하지 않았다.
- 27일 세션이 짧은 이유와 네 날짜 이외의 기록은 낸 봉 문서만으로 확인하지 않았다.
