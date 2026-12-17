#!/usr/bin/env bash
# 운영 구간 고정 — 호스트의 고정 파일 하나를 보고 · 쓰고 · 지운다. 런북 §7.2-e-1 「운영 구간 고정」.
#
#   session_pin.sh show        지금 고정이 무엇인가 (없으면 그렇게 말한다)
#   session_pin.sh set <sha>   40자 커밋 sha 로 고정 — 래퍼와 **같은** 거부, 그리고 그 리비전의
#                              코드 지문 정합을 통과해야 쓴다
#   session_pin.sh clear       고정 해제 — 다음 세션부터 origin/main
#
# 이 스크립트는 그 파일 **하나만** 쓴다 (0600 · 같은 디렉터리의 임시본을 `mv` 로 바꿔 쓰므로
# 반쯤 쓰인 고정이 보이는 순간이 없다). crontab · 다른 호스트 설정 · 저장소는 건드리지 않는다.
# 돌고 있는 세션에도 영향이 없다 — 고정은 **다음** 세션이 뜰 때 읽힌다.
#
# 환경 (래퍼·설치기와 같은 이름·기본값):
#   CP3_DAILY_SESSION_REF  고정 파일 (기본 $HOME/.config/kis-probes/tos-session-ref)
#   CP3_DAILY_MAIN         주 체크아웃 (기본 /home/deploy/project/kis_unified_sts)
#   CP3_CRON_DEST_DIR      설치본이 있는 자리 (기본 $HOME/.config/kis-probes) — 설치기의 손잡이
#
# rc: 0 성공 · 2 거부(인자 · 래퍼가 받지 않는 sha · 그 리비전의 지문이 어긋남) — 거부면 파일은 그대로다.
set -uo pipefail
umask 077

SCRIPT_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P) || exit 2
REF_FILE=${CP3_DAILY_SESSION_REF:-$HOME/.config/kis-probes/tos-session-ref}
MAIN=${CP3_DAILY_MAIN:-/home/deploy/project/kis_unified_sts}
# SAFETY: 받아도 되는 sha 인지는 래퍼가 판정한다 — 여기 판정을 따로 적으면 둘이 갈라지고, 래퍼가 거부하는 고정을 이 도구가 써 둘 수 있다
RUNNER=$SCRIPT_DIR/../runners/cp3_tenant_daily.sh
[ -f "$RUNNER" ] || { echo "ERROR: $RUNNER 가 없다" >&2; exit 2; }

# 고정을 실제로 읽는 것은 **설치된 래퍼**다 — cron 이 부르는 그 복사본(설치기 install_tenant_cron.sh
# 의 $DEST · 같은 이름·기본값). 저장소 복사본이 아니라 이것이 옛 판이면 고정은 cron 에 닿지 않는다.
INSTALLED=${CP3_CRON_DEST_DIR:-$HOME/.config/kis-probes}/run-cp3-tenant-daily.sh
PY=$MAIN/.venv/bin/python
WORK=

USAGE="사용법: $0 show | set <40자 커밋 sha> | clear"

# resolve [FILE] — 래퍼의 판정 한 줄. stdout 은 리비전(성공) 또는 사유(실패).
resolve() {
  CP3_DAILY_MAIN=$MAIN CP3_DAILY_SESSION_REF=${1:-$REF_FILE} \
    bash "$RUNNER" --session-ref
}

# digest_check <리비전> <작업 디렉터리> — 그 리비전에 **커밋된** 코드 지문이 그 리비전의
# 트리와 맞는가. 그 리비전의 사본을 꺼내 **그 사본 자신의** tos_redigest.py 로 잰다(이
# 체크아웃의 판도, 이 체크아웃의 소스도 아니다 — 고정이 가리키는 것은 저 리비전이다).
# stdout 은 사유. rc: 0 맞다 · 2 어긋났거나 잴 수 없다.
# 작업 디렉터리는 **부르는 쪽**이 만들어 트랩에 걸어 둔다 — 여기서 만들면 `$( )` 안에서
# 도는 이 함수의 변수가 부모에 닿지 않아 그 디렉터리가 남는다.
digest_check() {
  local rev=$1 work=$2 out rc
  [ -x "$PY" ] || { echo "$PY 가 없다 — 지문을 잴 수 없다"; return 2; }
  mkdir -p -- "$work/tree" || { echo "$work/tree 를 만들지 못했다"; return 2; }
  if ! git -C "$MAIN" archive "$rev" tos/src tos/runtime/src config/tos_runtime \
      tools/tos_redigest.py 2>"$work/archive.err" | tar -x -C "$work/tree"; then
    echo "그 리비전의 트리를 꺼내지 못했다 — $(tr '\n' ' ' <"$work/archive.err")"
    return 2
  fi
  out=$("$PY" "$work/tree/tools/tos_redigest.py" --check 2>&1)
  rc=$?
  [ "$rc" -eq 0 ] || { echo "$out"; return 2; }
  return 0
}

# installed_warning — 설치본이 고정을 읽을 수 있는 판인가. 아니면 한 줄 경고, rc 는 그대로 0:
# 고정 파일은 맞게 쓰였고 고쳐야 할 것은 설치본이다. 조용히 두면 운영자는 고정했다고 믿고
# cron 세션은 origin/main 에서 뜬다 — 그 하루를 보고 나서야 알게 된다.
installed_warning() {
  local lead
  if [ ! -f "$INSTALLED" ]; then
    lead="설치된 래퍼가 없다 ($INSTALLED)"
  elif grep -q -- '--session-ref' "$INSTALLED" 2>/dev/null; then
    return 0
  else
    lead="설치된 래퍼가 옛 판이다 ($INSTALLED 에 --session-ref 가 없다)"
  fi
  echo "⚠ $lead — cron 세션은 §7.2-e 의 install_tenant_cron.sh --apply 로 설치본을 새로 복사할 때까지 고정을 읽지 않고 origin/main 에서 뜬다. 저장소 복사본을 쓰는 restart_stock_tenant.sh 는 이미 고정을 따른다."
}

# leaf_reminder [구간] — `set` 과 `clear` 가 같이 찍는 §7.2-f-1 한 줄. 고정을 옮기는 것도
# **푸는 것도** 그 호스트에게는 머지와 같은 효과이고, 규칙이 바뀐 잎은 다음 부팅에서
# EngineReplayDiverged 로 영구히 막힌다. 구간을 알면 그것을 보는 명령을 **그대로** 찍는다 —
# 운영자가 런북을 찾아 조립하지 않도록.
leaf_reminder() {
  echo "결정 계약을 바꾼 커밋이 그 구간에 들어 있으면 런북 §7.2-f-1 의 잎 절차를 먼저 밟는다 — 고정을 옮기는 것은 그 호스트에게는 머지와 같다."
  [ -z "${1:-}" ] ||
    echo "  무엇이 들어오는지: git -C $MAIN log --oneline $1 -- config/tos_runtime"
}

case "${1:-}" in
show)
  [ -z "${2:-}" ] || { echo "$USAGE" >&2; exit 2; }
  # 「없음」은 래퍼와 같은 읽기다 — 그 자리에 아무것도 없고 심볼릭 링크도 아닐 때만. 무엇이든
  # 있으면 래퍼에게 묻고, 래퍼가 무엇인지 적어 거부한다(디렉터리 · 끊어진 링크 · 읽을 수 없는 파일).
  if [ ! -e "$REF_FILE" ] && [ ! -L "$REF_FILE" ]; then
    echo "고정 없음 — 세션은 origin/main 에서 뜬다 ($REF_FILE 없음)"
    exit 0
  fi
  out=$(resolve) || { echo "고정이 쓸 수 없는 상태다 — $out" >&2; exit 2; }
  ahead=$(git -C "$MAIN" rev-list --count "$out..origin/main" 2>/dev/null) || ahead='?'
  echo "고정 $out ($REF_FILE · origin/main 이 $ahead 커밋 앞)"
  git -C "$MAIN" --no-pager log -1 --format='  %h %ad %s' --date=short "$out" 2>/dev/null || true
  installed_warning
  ;;
set)
  SHA=${2:-}
  [ -n "$SHA" ] && [ -z "${3:-}" ] || { echo "$USAGE" >&2; exit 2; }
  tmp=$(mktemp) || exit 2
  dst=$tmp
  trap 'rm -f -- "$tmp" "$dst"; [ -z "$WORK" ] || rm -rf -- "$WORK"' EXIT
  # 운영자가 왜 이 구간을 고정했는지는 `#` 줄에 적는다 — 래퍼가 주석을 떼고 읽는다.
  printf '# 운영 구간 고정 — tools/tos_cp3/ops/session_pin.sh set · %s KST\n%s\n' \
    "$(TZ=Asia/Seoul date '+%F %T')" "$SHA" >"$tmp"
  # 래퍼는 자기가 읽은 파일을 사유에 적는다. 그 파일은 여기서는 검사용 임시본이므로, 운영자가
  # 손댈 자리(`$REF_FILE`)와 혼동하지 않도록 이름을 바꿔 적는다.
  if ! out=$(resolve "$tmp"); then
    echo "ERROR: 고정하지 않았다 ($REF_FILE 은 그대로다) — ${out//$tmp/«검사한 후보»}" >&2
    exit 2
  fi
  WORK=$(mktemp -d) || exit 2
  # SAFETY: 지문이 어긋난 리비전을 고정하면 tenant 세션 다섯이 다음 아침 부팅에서 ReleaseAdmissionRefused 로 전부 뜨지 않고, 그 아침이 되어서야 알게 된다
  if ! why=$(digest_check "$out" "$WORK"); then
    echo "ERROR: 고정하지 않았다 ($REF_FILE 은 그대로다) — $out 의 커밋된 코드 지문을 확인하지 못했다: $why" >&2
    exit 2
  fi
  mkdir -p "$(dirname -- "$REF_FILE")" || exit 2
  # 고정 파일 **자기 디렉터리**의 임시본에 쓰고 `mv -f` 로 바꾼다(/tmp 와 $HOME 은 다른 장치일
  # 수 있으므로 mktemp 자리를 옮기는 것이지, cp 로 제자리에 덮어쓰지 않는다).
  # SAFETY: 반쯤 쓰인 고정 파일이 보이는 순간이 없다 — 래퍼가 매 아침 그 파일을 읽고, 자른 sha 는 「40자 hex 가 아니다」로 그날 세션을 멈춘다
  dst=$(mktemp -- "$(dirname -- "$REF_FILE")/.tos-session-ref.XXXXXX") || exit 2
  cat -- "$tmp" >"$dst" || exit 2
  chmod 600 -- "$dst" || exit 2
  mv -f -- "$dst" "$REF_FILE" || exit 2
  ahead=$(git -C "$MAIN" rev-list --count "$out..origin/main" 2>/dev/null) || ahead='?'
  echo "고정 $out ($REF_FILE · origin/main 이 $ahead 커밋 앞)"
  echo "다음 세션부터 적용된다 — 돌고 있는 세션은 그대로다."
  leaf_reminder
  installed_warning
  ;;
clear)
  [ -z "${2:-}" ] || { echo "$USAGE" >&2; exit 2; }
  # 「있음」은 래퍼와 같은 읽기다 — 디렉터리·끊어진 링크도 지울 것이 있는 상태다(래퍼는 그것을
  # 거부한다). 무엇이었는지는 **지우기 전에** 묻는다: 지운 뒤에는 어느 구간이 origin/main 으로
  # 옮겨지는지 적을 수 없다. 읽을 수 없는 고정이었으면 구간 없이 §7.2-f-1 만 찍는다.
  if [ -e "$REF_FILE" ] || [ -L "$REF_FILE" ]; then
    prev=$(resolve) || prev=
    rm -f -- "$REF_FILE" || exit 2
    echo "고정 해제 ($REF_FILE 삭제) — 다음 세션부터 origin/main"
    leaf_reminder "${prev:+$prev..origin/main}"
  else
    echo "고정 없음 — 지울 것이 없다 ($REF_FILE)"
  fi
  ;;
-h | --help)
  echo "$USAGE"
  ;;
*)
  echo "$USAGE" >&2
  exit 2
  ;;
esac
