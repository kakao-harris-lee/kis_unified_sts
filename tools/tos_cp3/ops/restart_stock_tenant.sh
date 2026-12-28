#!/usr/bin/env bash
# CP-3 주식 MOCK tenant 장중 재시작 — 정지 → 평탄 확인(GET) → 잎 보관 → 그날 리비전 새 워크트리로 시작.
#
# 런북 docs/runbooks/tos-paper-boot.md §7.2-f «장중 모의 tenant 재시작» 의 정본.
# 시험: tests/tools/test_cp3_ops_restart.py (스크래치 · 가짜 값 · 브로커 호출 0).
# 운영자 상시 승인 2026-11-20: 모의 tenant 는 장중에 묻지 않고 고친다(커널 코드만 15:40 뒤).
#
# 사용법:
#   CP3_EXPECT_ACCOUNT_FP=<지문> bash tools/tos_cp3/ops/restart_stock_tenant.sh <종목> [태그]
#   bash tools/tos_cp3/ops/restart_stock_tenant.sh <종목> [태그] --expect-account-fingerprint <지문>
#   bash tools/tos_cp3/ops/restart_stock_tenant.sh <종목> --keep-leaf
# <태그> 는 보관되는 잎 이름에만 들어간다(기본 restart) — 왜 치웠는지가 디렉터리 이름에 남는다.
# --keep-leaf 는 4단계(잎 보관)만 건너뛴다 — 같은 날 같은 잎으로 다시 띄운다. 태그와 함께 줄 수 없다.
#
# 무엇을 하는가 (하나라도 어긋나면 멈추고, 그때까지 치운 것은 없다):
#   1. 지문·종목·주 체크아웃 확인, fetch, **그날 리비전 판정**(운영 구간 고정 — 런북 §7.2-e-1).
#      모의 계좌 지문이 없거나 고정이 틀렸으면 rc 2/1 — 여기까지 아무것도 건드리지 않는다.
#   2. 오늘 이 tenant 의 살아 있는 run 전부 TERM. pid 는 /proc 로 신원을 확인하고 보낸다(pid 재사용):
#      cmdline 이 러너가 아니면 건너뛰고, 러너인데 TOS_STOCK_SESSION_ROOT 가 이 자리가 아니면 rc 2
#      로 거부한다. 기다리는 상한은 러너의 정지 상수 합에서 **읽는다**(아래 STOP_WAIT_S).
#   3. 평탄 확인(GET 전용 · mock_flat_check.py). 보유가 있거나 **미체결 주문이 남아 있거나** 읽지
#      못하면 rc 2 로 끝내고 **잎을 그대로 둔다** — 포지션이 열린 잎을 보관하면 그 포지션은 어느
#      증거 사슬의 것도 아니게 된다. 보유는 mock_flatten.py 로, 미체결 주문은 모의투자 HTS 에서
#      취소한 뒤(런타임에 취소가 없다 · #948) 이 스크립트를 다시 돌린다.
#   4. 잎을 `<data>/archive/<종목>.<태그>-<날짜>-<시각>` 으로 **옮긴다**(지우지 않는다).
#      `--keep-leaf` 면 이 단계만 건너뛰고 잎을 그대로 둔다 — 다음 run 이 그 잎을 잇는다.
#      이을 잎이 없으면 1 에서 이미 rc 2 로 거부했다(그 경우 다음 run 은 genesis 다).
#   5. 1 에서 정한 리비전의 새 detached 워크트리 · 다음 run 번호 · 그날 정지 시각(달력에서 읽는다).
#   6. **러너를 띄우기 전에** 상시 승인 파일을 approvals-archive/ 로 옮긴다. 런타임은 부팅 시점에
#      그 경로에 있던 것을 결속하므로(bind_at_boot), 나중에 쓰면 `digest_changed_since_bound` 로
#      거부되고 그 세션은 송신 0 이다.
#   7. 세션 시작 → `render ok` 를 기다려 그날 상시 승인을 쓴다. 승인은 렌더된 설정의 코드 digest 에
#      묶이므로 머지 뒤의 옛 승인은 `code_digest_mismatch` 다 — 그래서 재시작마다 다시 쓴다.
#   7b. 그 세션의 **종료 점검 대기자**를 배경에 남긴다 (#1214). 래퍼의 6c 블록을 그대로
#      쓴다: `cp3_tenant_daily.sh <tenant> --session-end-check <run> <날짜>` 가 이 세션의
#      러너가 끝나기를 기다린 뒤 돌린다. 이 스크립트의 rc 와는 무관하다. 띄우기 전에 러너
#      pid 가 실제로 run_tenant_session.sh 로 exec 됐는지 확인한다(아래 ⚠).
#
# rc: 0 시작됨 · 1 실패(정지 안 됨 · fetch · 워크트리 · 달력) · 2 거부(지문·종목·평탄 아님) ·
#     4 세션이 `render ok` 전에 끝났다(승인 없음 = 송신 0).
#
# 환경 (cp3_tenant_daily.sh 와 같은 이름·기본값을 쓴다 — 새 이름을 만들지 않는다):
#   CP3_EXPECT_ACCOUNT_FP            모의 주식 계좌 지문. 필수 · 프로브 러너의 *_EXPECT_ACCOUNT_FP 와 같은 꼴
#   CP3_DAILY_MAIN                   주 체크아웃(.venv · .env.mock · git)  기본 /home/deploy/project/kis_unified_sts
#   CP3_DAILY_STATE                  상주 상태 루트                        기본 $HOME/.local/state/tos
#   CP3_DAILY_STOP_AT                정지 시각 강제(HH:MM). 비우면 그 트리의 달력에서 읽는다(#924 지연일 포함)
#   CP3_DAILY_STOP_AFTER_CLOSE_MIN   종료 + 분 (기본 10 — 러너와 같은 값)
#   CP3_DAILY_APPROVAL_WAIT_TRIES    `render ok` 대기 횟수 (기본 120)
#   CP3_DAILY_APPROVAL_WAIT_SLEEP_S  그 간격 초 (기본 10)
#   CP3_DAILY_END_CHECK_EXEC_WAIT_S  7b 의 대기자를 띄우기 전에 러너 pid 의 exec 을 확인하는
#                                    상한 초 (기본 10 · 0.2s 간격). 0 은 확인하지 않는다는
#                                    뜻이고, 확인되지 않으면 대기자를 띄우지 않는다
#   CP3_DAILY_SESSION_REF            운영 구간 고정 파일 (기본 $HOME/.config/kis-probes/tos-session-ref) — 래퍼가 읽는다
#   TOS_ENV_MOCK                     .env.mock 자리 (기본 $CP3_DAILY_MAIN/.env.mock)
#
# 코드(python 헬퍼 · 종목 집합)는 **이 스크립트가 있는 트리**에서 돌고, 세션은 그날 리비전의 새
# 워크트리에서 돈다. 일부러 다르다: 고친 판을 손으로 돌리면서도 세션은 머지된 판만 띄운다.
# 비밀값은 찍지 않는다 — 계좌 지문은 비가역 12자이고 키·토큰·계좌번호는 어디에도 나오지 않는다.
set -euo pipefail
umask 077

# positive_int VALUE DEFAULT — 래퍼(cp3_tenant_daily.sh)의 같은 이름·같은 뜻. 이 스크립트가
# **산술**을 하는 손잡이만 이것으로 읽는다. 0 이 뜻을 갖는 CP3_DAILY_END_CHECK_EXEC_WAIT_S
# 는 7b 에서 따로 읽는다(0 = 확인하지 않는다).
#
# SAFETY: `10#` — 선행 0 이 붙은 값(`08`)은 bash 산술에서 8진수로 읽혀 «value too great for base» 가 되고 그 오류는 이 스크립트를 중단시킨다 (#1353)
positive_int() {
  case $1 in '' | *[!0-9]*)
    printf '%s\n' "$2"
    return 0
    ;;
  esac
  local value=$((10#$1))
  if [ "$value" -gt 0 ]; then printf '%s\n' "$value"; else printf '%s\n' "$2"; fi
}

SCRIPT_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P) || exit 2
# 이 스크립트가 있는 트리의 루트. 워크트리에서도 그 워크트리를 가리킨다.
REPO=$(git -C "$SCRIPT_DIR" rev-parse --show-toplevel 2>/dev/null) ||
  REPO=$(CDPATH='' cd -- "$SCRIPT_DIR/../../.." && pwd -P)

MAIN=${CP3_DAILY_MAIN:-/home/deploy/project/kis_unified_sts}
ST=${CP3_DAILY_STATE:-$HOME/.local/state/tos}
PY=$MAIN/.venv/bin/python
ENV_MOCK=${TOS_ENV_MOCK:-$MAIN/.env.mock}
STOP_AFTER_CLOSE_MIN=${CP3_DAILY_STOP_AFTER_CLOSE_MIN:-10}
# 둘은 아래 rc 4 의 메시지에서 **곱해진다** — `08` 이면 그 메시지를 짓다가 끝나서, 세션은
# 떴고 승인은 없는데 운영자가 복구 한 줄도 받지 못한다 (#1353).
WAIT_TRIES=$(positive_int "${CP3_DAILY_APPROVAL_WAIT_TRIES:-}" 120)
WAIT_SLEEP_S=$(positive_int "${CP3_DAILY_APPROVAL_WAIT_SLEEP_S:-}" 10)

log() { printf '%s [restart %s] %s\n' "$(TZ=Asia/Seoul date '+%F %T')" "${SYM:-?}" "$*"; }
die() { log "FAIL rc=$1 — $2"; exit "$1"; }

# ── 1. 인자 · 지문 · 종목 ──────────────────────────────────────────────────
SYM=
TAG=
KEEP_LEAF=0
EXPECT_FP=${CP3_EXPECT_ACCOUNT_FP:-}
USAGE="사용법: $0 <6자리 종목> [태그 | --keep-leaf] [--expect-account-fingerprint <지문>]"
while [ $# -gt 0 ]; do
  case "$1" in
  --expect-account-fingerprint)
    [ $# -ge 2 ] || { echo "$USAGE" >&2; exit 2; }
    EXPECT_FP=$2
    shift 2
    ;;
  --keep-leaf) KEEP_LEAF=1; shift ;;
  -h | --help) echo "$USAGE"; exit 0 ;;
  -*) echo "알 수 없는 선택지 '$1'. $USAGE" >&2; exit 2 ;;
  *)
    if [ -z "$SYM" ]; then SYM=$1
    elif [ -z "$TAG" ]; then TAG=$1
    else echo "인자가 너무 많다. $USAGE" >&2; exit 2
    fi
    shift
    ;;
  esac
done
# SAFETY: 태그는 보관 디렉터리 이름에만 쓰인다 — `--keep-leaf` 와 함께 받으면 조용히 버려져, 운영자는 왜 치웠는지 이름에 남겼다고 믿는데 잎은 치워지지도 않는다
if [ "$KEEP_LEAF" = 1 ] && [ -n "$TAG" ]; then
  echo "ERROR: --keep-leaf 와 태그 '$TAG' 는 함께 쓸 수 없다 — 태그는 보관되는 잎 이름에만 쓰인다. $USAGE" >&2
  exit 2
fi
TAG=${TAG:-restart}
case "$SYM" in
[0-9][0-9][0-9][0-9][0-9][0-9]) ;;
*) echo "ERROR: 종목이 6자리 숫자가 아니다. $USAGE" >&2; exit 2 ;;
esac
case "$TAG" in
*[!A-Za-z0-9._-]*) echo "ERROR: 태그는 영숫자·._- 만 (보관 디렉터리 이름이 된다)" >&2; exit 2 ;;
esac
# 모의 계좌 지문은 **먼저** 요구한다 — 없으면 세션을 멈추기도 전에 거부한다(fail closed).
# 지문 자체는 비밀이 아니다(계좌번호의 sha256 앞 12자). 모르면 런북 §7.2-f 의 명령으로 구한다.
[ -n "$EXPECT_FP" ] ||
  { echo "ERROR: CP3_EXPECT_ACCOUNT_FP(또는 --expect-account-fingerprint)가 필요하다 — 어느 계좌를 읽어도 되는지 추측하지 않는다. 런북 §7.2-f" >&2; exit 2; }

# 종목 집합과 호스트 경로 예외는 **러너가 정본**이다 (setup_stock_mock_once.sh 와 같은 읽기).
RUNNER=$SCRIPT_DIR/../runners/cp3_tenant_daily.sh
[ -f "$RUNNER" ] || { echo "ERROR: $RUNNER 가 없다 — 종목 집합을 읽을 수 없다" >&2; exit 2; }
read_runner() { sed -n "s/^$1=\"\{0,1\}\([^\"]*\)\"\{0,1\}\$/\1/p" "$RUNNER" | head -1; }
STOCK_SYMBOLS=$(read_runner STOCK_SYMBOLS)
STOCK_LEGACY_SYMBOL=$(read_runner STOCK_LEGACY_SYMBOL)
if [ -z "$STOCK_SYMBOLS" ] || [ -z "$STOCK_LEGACY_SYMBOL" ]; then
  echo "ERROR: $RUNNER 에서 STOCK_SYMBOLS / STOCK_LEGACY_SYMBOL 을 읽지 못했다" >&2
  exit 2
fi
case " $STOCK_SYMBOLS " in
*" $SYM "*) ;;
*) echo "ERROR: $SYM 은 러너의 tenant 가 아니다 — STOCK_SYMBOLS 는 '$STOCK_SYMBOLS' 다" >&2; exit 2 ;;
esac

# 005930 만 호스트 경로에 종목이 없다 (2026-11-06 에 태어난 배포 그대로 · 러너의 같은 예외).
SUF=""
[ "$SYM" = "$STOCK_LEGACY_SYMBOL" ] || SUF="-$SYM"
LC=stock$SUF

[ -x "$PY" ] || die 2 "$PY 가 없다 (주 체크아웃 = CP3_DAILY_MAIN=$MAIN)"
[ -f "$ENV_MOCK" ] || die 2 "$ENV_MOCK 가 없다 (TOS_ENV_MOCK)"
[ -d "$ST/cp3-sessions" ] || die 2 "$ST/cp3-sessions 가 없다 (CP3_DAILY_STATE=$ST)"

DATA_PARENT=$ST/cp3-setup-d-stock-$SYM-data
# SAFETY: 이을 잎이 없는 `--keep-leaf` 는 다음 run 을 genesis 로 만든다 — 같은 잎을 잇겠다고 말한 운영자가 새 증거 사슬을 받는다. 아직 아무것도 멈추지 않은 자리에서 거부한다
[ "$KEEP_LEAF" = 0 ] || [ -d "$DATA_PARENT/$SYM" ] ||
  die 2 "--keep-leaf 인데 잎 $DATA_PARENT/$SYM 이 없다 — 이을 잎이 없으면 다음 run 은 genesis 다. 아무것도 멈추지 않았다"

# 정지 상한도 **세션 러너가 정본이다** — 120 을 여기에 또 적지 않는다. 읽는 것은 **이 스크립트가
# 있는 트리**의 러너다(돌고 있는 세션은 그날 리비전의 워크트리에서 떴으므로 다른 판일 수 있다).
# 상한은 계약이 아니라 기다림의 바닥이고, 두 판이 갈라졌다면 그 사실 자체가 손볼 거리다.
# run_tenant_session.sh 의
# 정지 경로는 차례로 run(SIGKILL_AFTER_S) → producer(PRODUCER_SIGKILL_AFTER_S) →
# band(BAND_PROCESS_KILL_AFTER_S) → 대기자(stop_wait 의 5s)이고, 그 합이 TERM 한 번이 끝나는
# 데 걸릴 수 있는 최대다. 셋 중 하나라도 못 읽으면 추측하지 않고 거부한다(아직 아무것도 안 건드렸다).
SESSION_RUNNER=$SCRIPT_DIR/../runners/run_tenant_session.sh
[ -f "$SESSION_RUNNER" ] || die 2 "$SESSION_RUNNER 가 없다 — 정지 상한을 읽을 수 없다"
read_stop_const() { sed -n "s/^$1=\([0-9][0-9]*\)\$/\1/p" "$SESSION_RUNNER" | head -1; }
RUN_KILL_S=$(read_stop_const SIGKILL_AFTER_S)
PRODUCER_KILL_S=$(read_stop_const PRODUCER_SIGKILL_AFTER_S)
BAND_KILL_S=$(read_stop_const BAND_PROCESS_KILL_AFTER_S)
# stop_wait() 의 유예는 상수가 아니라 호출의 리터럴(`stop_supervised "$WAIT_PID" 5`)이다.
WAITER_KILL_S=5
if [ -z "$RUN_KILL_S" ] || [ -z "$PRODUCER_KILL_S" ] || [ -z "$BAND_KILL_S" ]; then
  die 2 "$SESSION_RUNNER 에서 정지 상수(SIGKILL_AFTER_S · PRODUCER_SIGKILL_AFTER_S · BAND_PROCESS_KILL_AFTER_S)를 읽지 못했다"
fi
# SAFETY: `10#` — 러너에 선행 0 이 붙은 상수(`090`)가 적히면 이 합이 8진수로 읽혀 «value too great for base» 로 스크립트를 중단시킨다. 아직 아무것도 멈추지 않은 자리라 안전한 쪽이지만, 재시작은 왜 끝났는지 한 줄도 남기지 못한다 (#1353)
STOP_WAIT_S=$((10#$RUN_KILL_S + 10#$PRODUCER_KILL_S + 10#$BAND_KILL_S + WAITER_KILL_S))
STOP_POLL_S=2
STOP_TRIES=$(((STOP_WAIT_S + STOP_POLL_S - 1) / STOP_POLL_S + 1))

# 세션이 뜨는 리비전은 **래퍼에게 묻는다** (`--session-ref`): origin/main, 또는 운영 구간 고정
# 파일이 있으면 그 sha (런북 §7.2-e-1). fetch 를 먼저 하는 것은 그 sha 가 이 저장소의 객체인지
# · origin/main 의 조상인지를 래퍼가 지금 확인할 수 있어야 하기 때문이고, 둘 다 **아직 아무것도
# 멈추거나 치우지 않은 자리**에서 끝낸다 — 고정이 틀렸다는 이유로 세션이 멈춘 채 남지 않는다.
# SAFETY: 고정 파일을 여기서 따로 해석하지 않는다 — 두 해석이 갈라지면 cron 세션과 손 재시작이 서로 다른 판으로 돌고, 그 잎의 증거 사슬은 어느 리비전의 것도 아니게 된다
git -C "$MAIN" fetch -q origin || die 1 "git fetch 실패 ($MAIN)"
SESSION_REF=$(CP3_DAILY_MAIN=$MAIN bash "$RUNNER" --session-ref) ||
  die 1 "그날 리비전을 정하지 못했다 — $SESSION_REF"
log "그날 리비전 $SESSION_REF"

TODAY=$(TZ=Asia/Seoul date +%F)
D=${TODAY//-/}
CUSTODY_ROOT=$ST/cp3-setup-d-stock$SUF-custody
TRANSPORT_CONFIG=$ST/cp3-setup-d-stock$SUF-ops/kis_mock_transport.yaml
PRODUCER_REL=config/tos_probes/cp3-live-producer-stock-$SYM.yaml
log "트리 코드 $REPO · 주 체크아웃 $MAIN · 상태 $ST · 계좌 지문 $EXPECT_FP"

# ── 2. 오늘 이 tenant 의 run 전부 정지 ────────────────────────────────────
for R in "$ST/cp3-sessions/$LC"-r*-"$D"; do
  [ -f "$R/runner.pid" ] || continue
  P=$(cat "$R/runner.pid")
  kill -0 "$P" 2>/dev/null || continue
  # pid 는 재사용된다. 세션이 죽은 뒤 runner.pid 에 남은 번호를 지금 다른 프로세스가 갖고
  # 있으면, 여기서 TERM 을 보내는 것은 남의 프로세스를 죽이는 것이다. 그래서 보내기 전에
  # /proc 로 신원을 확인한다 — cmdline 이 러너가 아니면 **남의 pid** 로 보고 건너뛰고(한 줄 남긴다),
  # 러너인데 세션 자리가 다르면 아래에서 **거부한다**(그것은 남이 아니라 내 가정이 틀린 것이다).
  CMDLINE=$(tr '\0' ' ' <"/proc/$P/cmdline" 2>/dev/null) || CMDLINE=""
  case "$CMDLINE" in
  *run_tenant_session.sh*) ;;
  *)
    log "skip $R (pid $P 는 run_tenant_session.sh 가 아니다 — pid 재사용으로 본다)"
    continue
    ;;
  esac
  # environ 은 같은 사용자의 프로세스만 읽을 수 있다. 읽히면 그 세션 자리까지 맞는지 보고,
  # 못 읽으면 cmdline 확인만으로 간다(읽기 실패를 불일치로 읽지 않는다).
  #
  # ⚠ 여기서 어긋나면 **건너뛰지 않고 거부한다**(rc 2). cmdline 이 run_tenant_session.sh 인데
  # 자리가 다르다는 것은 「이 pid 는 남이니 무시해도 된다」가 아니라 「이 tenant 의 러너가 어딘가
  # 살아 있는데 그게 어디인지 내 가정과 다르다」는 뜻이다. 그대로 진행하면 **돌고 있는 세션 옆에서**
  # 잎을 보관하고 두 번째 세션을 띄운다. 경로는 realpath 로 비교한다 — CP3_DAILY_STATE 끝의 `/`
  # 하나, 심볼릭 링크 하나로 문자열이 갈라진다.
  # ⚠ `printf … | grep -q` 를 쓰지 않는다: grep -q 가 먼저 끝나면 printf 가 EPIPE 로 죽고
  # pipefail 이 그 파이프라인을 실패로 만든다. here-string 으로 받는다.
  ENVIRON=$(tr '\0' '\n' <"/proc/$P/environ" 2>/dev/null) || ENVIRON=""
  ENV_ROOT=$(grep -m1 '^TOS_STOCK_SESSION_ROOT=' <<<"$ENVIRON") || ENV_ROOT=""
  ENV_ROOT=${ENV_ROOT#TOS_STOCK_SESSION_ROOT=}
  if [ -n "$ENV_ROOT" ]; then
    RP_ENV=$(realpath -m -- "$ENV_ROOT" 2>/dev/null) || RP_ENV=""
    RP_R=$(realpath -m -- "$R" 2>/dev/null) || RP_R=""
    if [ -z "$RP_ENV" ] || [ -z "$RP_R" ] || [ "$RP_ENV" != "$RP_R" ]; then
      die 2 "pid $P 는 run_tenant_session.sh 인데 그 TOS_STOCK_SESSION_ROOT 가 이 자리가 아니다 ($ENV_ROOT ≠ $R) — 이 tenant 의 러너가 다른 자리에서 살아 있을 수 있다. 무엇이 돌고 있는지 확인하기 전에는 잎을 건드리지 않는다"
    fi
  fi
  kill -TERM "$P"
  log "stop sent $R (pid $P · 상한 ${STOP_WAIT_S}s = 러너의 정지 상수 합)"
  for _ in $(seq 1 "$STOP_TRIES"); do kill -0 "$P" 2>/dev/null || break; sleep "$STOP_POLL_S"; done
  kill -0 "$P" 2>/dev/null && die 1 "${STOP_WAIT_S}s 뒤에도 살아 있다: $R (pid $P)"
done

# ── 3. 평탄 확인 — GET 전용. 보유가 있으면 잎을 그대로 두고 멈춘다 ────────
rc=0
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=$REPO "$PY" -P \
  -m tools.tos_cp3.ops.mock_flat_check "$SYM" \
  --expect-account-fingerprint "$EXPECT_FP" --env-file "$ENV_MOCK" \
  --transport-yaml "$TRANSPORT_CONFIG" || rc=$?
if [ "$rc" != 0 ]; then
  # SAFETY: `--keep-leaf` 에서는 mock_flatten 을 권하지 않는다 — 그 보유는 이 잎이 아는 포지션일 수 있고, 손으로 팔면 브로커 0주 · 잎 1주로 갈라져 보유 증명이 나오지 않아 그 잎의 청산이 영영 막힌다 (실제 사례 12-03 005930 · docs/plans/2026-12-09-tos-window1-gate-record.md §4 의 4 — 깨끗한 날 0/5, 잎을 바꿔야 풀렸다)
  [ "$KEEP_LEAF" = 0 ] ||
    die 2 "평탄하지 않거나(보유 · 미체결 주문) 읽지 못했다 (mock_flat_check rc=$rc) — 잎과 승인을 그대로 두고 재시작하지 않았다.
--keep-leaf 에서는 mock_flatten 으로 풀지 않는다: 그 보유는 이 잎이 아는 포지션일 수 있고, 손으로 팔면 잎과 브로커가 어긋나 그 잎의 청산이 막힌다.
보유나 미체결을 안은 채 같은 잎으로 다시 띄우는 것은 런북 §7.2-f 의 손 시작 블록(RUN=2)이고, 그것은 운영자 결정이다"
  die 2 "평탄하지 않거나(보유 · 미체결 주문) 읽지 못했다 (mock_flat_check rc=$rc) — 잎을 그대로 두고 재시작하지 않았다.
보유가 있으면 먼저: PYTHONPATH=$REPO $PY -P -m tools.tos_cp3.ops.mock_flatten $SYM --expect-account-fingerprint <지문> --env-file $ENV_MOCK --transport-yaml $TRANSPORT_CONFIG
미체결 주문이 남아 있으면 모의투자 HTS 에서 취소한다 — 런타임에 취소가 없다(#948)"
fi

# ── 4. 잎 보관 (옮긴다 · 지우지 않는다) ───────────────────────────────────
if [ "$KEEP_LEAF" = 1 ]; then
  log "잎 유지: $DATA_PARENT/$SYM (다음 run 이 이 잎을 잇는다)"
elif [ -d "$DATA_PARENT/$SYM" ]; then
  mkdir -p "$DATA_PARENT/archive"
  ARCHIVED=$DATA_PARENT/archive/$SYM.$TAG-$D-$(TZ=Asia/Seoul date +%H%M%S)
  [ -e "$ARCHIVED" ] && die 1 "$ARCHIVED 이 이미 있다 — 덮어쓰지 않는다"
  mv "$DATA_PARENT/$SYM" "$ARCHIVED"
  log "잎 보관: $ARCHIVED (다음 run 이 새 genesis 를 만든다)"
else
  log "잎 $DATA_PARENT/$SYM 이 없다 — 다음 run 이 genesis 다"
fi

# ── 5. run 번호 · 그날 리비전 새 워크트리 · 그날 정지 시각 ────────────────
N=1
while [ -e "$ST/cp3-sessions/$LC-r$N-$D" ]; do N=$((N + 1)); done
SESSION=$ST/cp3-sessions/$LC-r$N-$D
WT=$ST/measure/wt-cp3-$LC-r$N-$D
[ -e "$WT" ] && die 1 "$WT 이 이미 있다 — 거부"
mkdir -p "$ST/measure"
git -C "$MAIN" worktree add -q --detach "$WT" "$SESSION_REF" || die 1 "worktree add 실패: $WT"
log "워크트리 $WT @ $(git -C "$WT" rev-parse --short=12 HEAD) (detached $SESSION_REF)"

# 정지 시각은 **그 트리의 달력**에서 읽는다 — 개장 지연일(#924)에 15:40 을 박아 두면 그날
# 세션이 장중에 멎는다. 러너와 같은 읽기(tools/tos_cp3/session_day.py) · 같은 손잡이.
STOP_AT=${CP3_DAILY_STOP_AT:-}
if [ -z "$STOP_AT" ]; then
  STOP_AT=$(PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=$WT "$PY" -P -m tools.tos_cp3.session_day \
    stop-at --producer-config "$WT/$PRODUCER_REL" --repo-root "$WT" --date "$TODAY" \
    --after-close-min "$STOP_AFTER_CLOSE_MIN" 2>&1) || {
    git -C "$MAIN" worktree remove "$WT" 2>/dev/null || true
    die 1 "정지 시각을 $WT/$PRODUCER_REL 의 달력에서 구하지 못했다: $STOP_AT"
  }
  log "stop_at $STOP_AT (달력 + ${STOP_AFTER_CLOSE_MIN}m)"
else
  log "stop_at $STOP_AT (CP3_DAILY_STOP_AT)"
fi

# ── 6. 세션 자리 · 상시 승인 치우기 (러너를 띄우기 **전에**) ──────────────
export TOS_REPO=$WT TOS_PYTHON=$PY TOS_STOCK_SYMBOL=$SYM TOS_STOCK_BOOT_DELAY_S=0 \
  TOS_STOCK_SESSION_ROOT=$SESSION TOS_STOCK_DATA_PARENT=$DATA_PARENT \
  TOS_STOCK_ENV_MOCK=$ENV_MOCK TOS_STOCK_CUSTODY_ROOT=$CUSTODY_ROOT \
  TOS_STOCK_KIS_MOCK_TRANSPORT_CONFIG=$TRANSPORT_CONFIG TOS_STOCK_STOP_AT=$STOP_AT
mkdir -m 700 "$SESSION"
# «이 세션은 종료 점검을 돌릴 래퍼가 시작했다» — the marker the wrapper's interrupted
# report reads before it says a word (§7.2-f-2). Written here, in the same breath as
# the directory, because a waiter IS arranged for this session below (#1214): without
# it a restart cut down by a reboot would stay unreported, as it was before.
: >"$SESSION/.end_check_expected"
mkdir -p "$CUSTODY_ROOT/approvals-archive"
APPROVAL=$CUSTODY_ROOT/approvals/standing-session.yaml
if [ -f "$APPROVAL" ]; then
  PREV=$CUSTODY_ROOT/approvals-archive/standing-session.$D-r$N-prev-$(TZ=Asia/Seoul date +%H%M%S).yaml
  mv "$APPROVAL" "$PREV"
  log "이전 상시 승인 보관: $PREV"
fi

# ── 7. 시작 ───────────────────────────────────────────────────────────────
cd "$WT"
set -a
# shellcheck source=/dev/null
. tools/tos_cp3/runners/stock-mock-session.env.example
set +a
nohup bash tools/tos_cp3/runners/run_tenant_session.sh >"$SESSION/runner.out" 2>&1 &
RUNNER_PID=$!
echo "$RUNNER_PID" >"$SESSION/runner.pid"
log "시작: $LC r$N pid $RUNNER_PID · 세션 $SESSION"

# ── 7b. 이 세션의 종료 점검 대기자 (#1214) ────────────────────────────────
# 재시작은 세션을 **배경으로** 띄우고 돌아오므로 래퍼의 꼬리(§7.2-f-2 의 종료 점검)가
# 이 세션에는 한 번도 돌지 않았다 — 그 저녁은 보유·미체결을 아무도 조회하지 않고
# `sts tos day` 는 그 날을 `end_check: null` 로 두었다. 래퍼의 그 블록을 **그대로**
# 쓴다(복사하지 않는다 — 판정이 둘로 갈라지면 어느 쪽도 정본이 아니다): 대기자는 이
# 세션의 러너가 끝나기를 기다린 뒤 `--session-end-check` 로 그 블록을 돌린다.
#
# runner.pid 를 쓴 **직후**다. 아래의 `render ok` 대기나 승인 쓰기가 실패해도(rc 4 ·
# rc 1) 이 스크립트는 세션을 그대로 두고 끝나므로, 그 저녁도 점검되어야 한다.
# 계좌 지문은 이 호출의 환경($CP3_EXPECT_ACCOUNT_FP)을 그대로 물려받는다 — 무인 cron
# 호출이 호스트 파일에서 읽는 그 값을, 손 재시작은 운영자에게서 이미 받았다.
# ⚠ `$!` 는 아직 **exec 하기 전의** 포크된 자식이다 — 그 짧은 순간 /proc 의 cmdline 은
# 여전히 이 스크립트의 것이다. 대기자는 「러너가 아직 돈다」를 바로 그 cmdline 으로 가리므로,
# 첫 조회가 그 창에 들어간 대기자는 「이미 끝났다」로 읽고 **장중에** 평탄 점검을 돌려서 그
# 저녁의 점검을 가로막는 기록을 써 버린다(#1352 리뷰 LOW). 그래서 exec 을 **여기서** 확인한
# 뒤에 대기자를 띄운다 — 그 창은 부모만 관찰할 수 있고, 한 번 exec 되면 cmdline 은 그대로다.
# SAFETY: 확인되지 않으면 대기자를 아예 띄우지 않는다 — 장중에 도는 점검은 그 저녁의 점검을 가로막는 기록을 남긴다. 대기자가 없는 세션은 지문(.end_check_expected)대로 다음 정규 실행이 「끊겼다」로 알린다
EXEC_WAIT_S=${CP3_DAILY_END_CHECK_EXEC_WAIT_S:-10}
case $EXEC_WAIT_S in '' | *[!0-9]*) EXEC_WAIT_S=10 ;; esac
# SAFETY: `10#` — 선행 0 이 붙은 값(`08`)은 아래 산술에서 8진수로 읽혀 «value too great for base» 가 되고 그 오류는 이 스크립트를 중단시킨다: 러너는 이미 떴고 대기자는 뜨지 않은 자리에서 끝나, 그 세션의 저녁 점검이 사라진다 (#1352 리뷰 2라운드)
# 0 은 여기서 뜻이 있다(확인하지 않는다 = 대기자를 띄우지 않는다), 그래서 되돌리지 않는다.
EXEC_WAIT_S=$((10#$EXEC_WAIT_S))
EXEC_POLL_S=0.2
EXEC_TRIES=$((EXEC_WAIT_S * 5))
EXEC_CONFIRMED=0
i=0
while [ "$i" -lt "$EXEC_TRIES" ]; do
  CMD=$(tr '\0' ' ' <"/proc/$RUNNER_PID/cmdline" 2>/dev/null) || CMD=""
  case "$CMD" in *run_tenant_session.sh*) EXEC_CONFIRMED=1; break ;; esac
  # 벌써 사라졌으면 확인할 것이 없다 — 그것도 대기자를 띄우지 않는 이유다.
  kill -0 "$RUNNER_PID" 2>/dev/null || break
  sleep "$EXEC_POLL_S"
  i=$((i + 1))
done

END_CHECK_TENANT=STOCK
[ "$SYM" = "$STOCK_LEGACY_SYMBOL" ] || END_CHECK_TENANT=STOCK:$SYM
END_CHECK_LOG=$SESSION/session-end-check.log
if [ "$EXEC_CONFIRMED" = 1 ]; then
  nohup bash "$RUNNER" "$END_CHECK_TENANT" --session-end-check "$N" "$TODAY" \
    >>"$END_CHECK_LOG" 2>&1 &
  log "종료 점검 대기자 pid $! — 세션이 끝나면 돌린다 ($END_CHECK_LOG)"
else
  log "종료 점검 대기자를 띄우지 않았다 — pid $RUNNER_PID 가 ${EXEC_WAIT_S}s 안에 run_tenant_session.sh 로 바뀌지 않았다. 장중 점검이 그 저녁의 점검을 가로막지 않게 한다 — 이 세션은 .end_check_expected 가 있으니 다음 정규 실행이 「끊겼다」로 알린다 (런북 §7.2-f-2)"
fi

# 그날 상시 승인은 **렌더된** 설정에 묶인다. 머지 뒤의 옛 승인은 `code_digest_mismatch` 이므로
# 재시작마다 다시 쓴다 — `render ok` 뒤, 첫 진입 전. 대기는 유한하다(기본 20분): 장중 재시작의
# 렌더는 개장 뒤라 몇 분 안에 오고, 걸린 세션에서 이 루프가 운영자 터미널을 영구히 붙잡지 않는다.
# 승인을 손으로 쓰는 **그대로의** 명령. 아래 자동 쓰기가 실패했거나 rc 4 로 끝났을 때 이 한 줄을
# 찍는다 — 운영자가 런북을 찾아 조립하지 않도록, 실제로 돌릴 수 있는 꼴로.
approval_cmd() {
  printf '%s\n' "cd $WT && PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=tos/runtime/src:tos/src $PY -c 'import sys;from tos_runtime.compose.cli import main;sys.exit(main(sys.argv[1:]))' write-standing-approval --config-dir $SESSION/render --custody-root $CUSTODY_ROOT --environment-label paper --trading-date $TODAY"
}

i=0
while [ "$i" -lt "$WAIT_TRIES" ]; do
  grep -q 'render ok' "$SESSION/session.log" 2>/dev/null && break
  kill -0 "$RUNNER_PID" 2>/dev/null || break
  sleep "$WAIT_SLEEP_S"
  i=$((i + 1))
done
if ! grep -q 'render ok' "$SESSION/session.log" 2>/dev/null; then
  if kill -0 "$RUNNER_PID" 2>/dev/null; then
    log "복구 — 'render ok' 가 $SESSION/session.log 에 뜬 뒤 이 줄 그대로:"
    log "  $(approval_cmd)"
    die 4 "$((WAIT_TRIES * WAIT_SLEEP_S))s 안에 'render ok' 가 없다 — 승인을 쓰지 않았다(송신 0). 세션은 그대로 둔다: $SESSION/session.log"
  fi
  die 4 "세션이 'render ok' 전에 끝났다 — 승인 없음(송신 0): $SESSION/runner.out"
fi
arc=0
(
  cd "$WT" &&
    PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=tos/runtime/src:tos/src "$PY" -c \
      'import sys;from tos_runtime.compose.cli import main;sys.exit(main(sys.argv[1:]))' \
      write-standing-approval --config-dir "$SESSION/render" \
      --custody-root "$CUSTODY_ROOT" --environment-label paper --trading-date "$TODAY"
) >"$SESSION/approval.out" 2>&1 || arc=$?
log "write-standing-approval rc=$arc ($SESSION/approval.out)"
if [ "$arc" != 0 ]; then
  log "복구 — 고친 뒤 이 줄 그대로(쓰다 만 파일이 이미 있으면 끝에 --replace):"
  log "  $(approval_cmd)"
  die 1 "상시 승인 쓰기 실패 rc=$arc — 승인 없이는 송신 0 ($SESSION/approval.out)"
fi
log "완료 — 볼 것: $SESSION/session.log (band line ok · === BOOT) · sts tos status"
