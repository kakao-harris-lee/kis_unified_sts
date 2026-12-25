"""`sts tos` — TOS 운영 명령: 조회 · 내보내기 · 명시적 쓰기.

갈래는 ``tos_cmd`` 의 도움말이 적는다. 본체는 ``tools/tos_cp3/`` 고 여기는 click
래퍼뿐이다 — 상태판 로직은 CP-3 도구(``session_inputs``)를 재사용하므로 그 옆에 둔다.

* ``status`` → ``tools/tos_cp3/status_board.py``
* ``inspect`` → ``tools/tos_cp3/inspect_session.py`` (로드맵
  ``docs/plans/2026-11-11-tos-platform-roadmap.md`` §P1). 그 모듈은 방화벽
  (TOS-FW-R)상 ``tos`` 를 import 할 수 없으므로 평가 본체
  ``tos/runtime/cp3/inspect_session.py`` 를 별 프로세스로 돌린다.
* ``export-bars`` → ``tools/tos_cp3/export_bars.py``. 같은 점검을 ``--json`` 으로
  받아 대시보드가 이미 읽기 전용으로 bind-mount 한 디렉터리에 원자적으로 쓴다
  (§P1 둘째 항목의 호스트 측). 컨테이너는 그 파일을 **경로로만** 연다.
* ``replay`` → ``tools/tos_cp3/replay.py`` (리플레이 계획
  ``docs/plans/2026-11-27-tos-replay-plan.md``). 과거 분봉을 그 tenant 의
  ``fields.yaml`` 로 평가해 저널 한 벌을 만들고, 같은 ``inspect`` 하위 프로세스로
  봉별 결정을 받아 결정 구간표와 가상 손익을 낸다. 머지 전에 「이 tenant YAML
  변경이 결정을 어떻게 바꾸는지」를 보는 자리다. CI 가 대조하는 고정본은 **합성**
  분봉이다(``tools/tos_cp3/synthetic_bars.py``) — 저장소가 공개라 시세 데이터를
  커밋하지 않는다.
* ``ingest-bars`` → ``tools/tos_cp3/ingest_session_bars.py``. tenant 세션이 이미
  쥔 분봉(``producer/market``)을 호스트의 과거 저장소로 모아, ``replay
  --data-root`` 가 읽을 수 있는 날을 하루씩 늘린다. 기본은 dry-run 이고 쓰려면
  ``--write`` 가 필요하다 — 이미 있는 하루는 그 분을 전부 담고 겹치는 분이 전부
  같은 사본으로만 덮는다.
* ``perf`` → ``tools/tos_cp3/perf.py`` (활용 계획
  ``docs/plans/2026-11-19-tos-usage-plan.md`` §5 «`sts tos perf` 최소판»).
  tenant 잎 evidence 만 읽어 종목·날짜별 체결 수 · 손익 · 승 · 보유 수량을 센다.
* ``day`` → ``tools/tos_cp3/day_report.py`` (한 바퀴 계획
  ``docs/plans/2026-11-29-tos-full-loop-trial-plan.md`` §4 A3). tenant·날짜별 진입 ·
  청산 · 왕복 · 손익 · 보유 · 미해결 · 포지션 값 부재 사유 · 부팅 결과를 한 표로.
  세는 규칙은 ``perf`` 와 ``status`` 의 것을 그대로 부른다.
* ``export-days`` → 같은 모듈. ``day --json`` 과 같은 문서(``tos-days/1``)를
  ``export-symbols`` 와 같은 디렉터리에 쓴다.
* ``export-symbols`` → ``tools/tos_cp3/export_symbols.py`` (같은 계획 §5
  «종목별 운영 화면»). ``perf`` 와 ``status`` 가 이미 센 것을 종목 하나의 줄로 모아
  ``export-bars`` 와 같은 디렉터리에 쓴다. 대시보드는 그 파일을 경로로만 연다.
* ``account-risk`` → ``tools/tos_cp3/account_risk_records.py`` (계좌 위험 설계
  ``docs/plans/2026-12-05-tos-account-risk-design.md`` §4.4 · §6 A4). ``verdict`` 는
  설정 · 기록 · 사실을 꿰어 그 계좌의 판정을 다시 내고(읽기 전용 · 막힌 판정은 종료코드
  1), ``records`` 와 ``record`` 는 운영자 기록(MDD 해제 · 원장 밖 청산 · 계좌 초기화 ·
  지난 날 확인)을 추가 전용 JSON Lines 로 읽고 쓴다. 하위 명령과 옵션은 그 모듈의 파서가
  한 자리에서 말하므로 여기서는 인자를 그대로 넘긴다 — ``sts tos account-risk --help``.
* ``export-status`` → ``tools/tos_cp3/export_status.py`` (가독성 계획
  ``docs/plans/2026-11-25-tos-operator-page-legibility-plan.md`` §4 ① «상태 띠»).
  ``status`` 가 이미 내린 판정에서 화면이 읽을 것만 골라 같은 디렉터리에 쓴다 —
  호스트 경로 · 릴리스 digest · 커밋은 떼고.
"""

from __future__ import annotations

import sys
from pathlib import Path

import click

_REPO_ROOT = Path(__file__).resolve().parents[2]


def _ensure_tools_importable() -> None:
    """하위 명령이 본문에서 지연 import 하는 ``tools.tos_cp3`` 의 경로를 보장한다.

    wheel 은 ``shared`` · ``services`` · ``cli`` 만 싣고 ``tools`` 는 싣지 않는다
    (``pyproject.toml`` 의 ``[tool.hatch.build.targets.wheel]``). 호스트의 editable
    설치는 이미 저장소 루트를 ``sys.path`` 에 두므로 여기서는 no-op 이고, 루트가
    없는 실행에서만 일한다. import 를 명령 본문에 두는 것은 별 이유다 — 모듈
    최상위로 올리면 ``sts --help`` 가 CP-3 도구 전부를 로드한다.
    """
    if str(_REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(_REPO_ROOT))


@click.group("tos")
def tos_cmd() -> None:
    """TOS 운영 — 조회 · 내보내기 · 명시적 쓰기.

    \b
    조회(stdout 만):      status · inspect · perf · day · replay
                          account-risk verdict · records (계좌 판정 · 운영자 기록)
    내보내기(JSON 1개를 쓴다): export-status · export-symbols · export-bars · export-days
    명시적 쓰기:          ingest-bars --write (기본 dry-run — 과거 분봉 저장소)
                          replay --golden update (커밋된 결정 정답)
                          account-risk record <종류> --write (기본 dry-run — 운영자 기록)

    \b
    Examples:
        sts tos status
        sts tos status --date 2026-10-22
        sts tos status --json
        sts tos inspect stock-r1-20261110 --from 09:00 --to 10:00
        sts tos replay --tree cp3-setup-d-stock-005380 --from 2026-09-01 --to 2026-10-08
        sts tos ingest-bars --write
        sts tos perf
        sts tos day
        sts tos day --from 2026-12-03 --to 2026-12-09 --json
        sts tos export-days
        sts tos export-symbols
        sts tos export-status
        sts tos account-risk verdict --account stock-mock
        sts tos account-risk records --account stock-mock
    """


@tos_cmd.command("status")
@click.option("--date", "date", default=None, help="YYYY-MM-DD (기본: 오늘 KST)")
@click.option(
    "--state-dir",
    default=None,
    help="상태 루트 (기본: config/tos_status_board.yaml 의 state_dir)",
)
@click.option(
    "--config",
    "config_path",
    default=None,
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="상태판 설정 YAML (기본: config/tos_status_board.yaml)",
)
@click.option("--json", "as_json", is_flag=True, help="JSON 으로 출력")
def tos_status(
    date: str | None, state_dir: str | None, config_path: Path | None, as_json: bool
) -> None:
    """한 장 상태판 — 오늘 무엇이 돌았고 무엇이 막혔나.

    CP-3 tenant 세션(부팅·종료·digest, 틱·보류 사유, VENUE_BAND_OBSERVED,
    생산자 지연)과 상주 paper 세션을 상태 디렉터리에서 읽기만 해서 보여 준다.
    막힘이 하나라도 있으면 종료코드 1.
    """
    _ensure_tools_importable()
    from tools.tos_cp3 import status_board

    text, code = status_board.run(
        config_path=config_path or status_board.DEFAULT_CONFIG_PATH,
        state_dir=state_dir,
        date=date,
        as_json=as_json,
    )
    click.echo(text, nl=False)
    sys.exit(code)


@tos_cmd.command("inspect")
@click.argument("session")
@click.option("--from", "window_from", default=None, help="KST HH:MM (포함)")
@click.option("--to", "window_to", default=None, help="KST HH:MM (포함)")
@click.option(
    "--data-dir",
    default=None,
    help="tenant durable-set 잎 (기본: 렌더 매니페스트에서 도출)",
)
@click.option(
    "--evidence/--no-evidence",
    "with_evidence",
    default=True,
    help="--no-evidence 는 규칙만 본다 — durable set 을 열지 않는다",
)
@click.option(
    "--state-dir",
    default=None,
    help="상태 루트 (기본: config/tos_status_board.yaml 의 state_dir)",
)
@click.option(
    "--config",
    "config_path",
    default=None,
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="상태판 설정 YAML (기본: config/tos_status_board.yaml)",
)
@click.option("--json", "as_json", is_flag=True, help="JSON 으로 출력")
def tos_inspect(
    session: str,
    window_from: str | None,
    window_to: str | None,
    data_dir: str | None,
    with_evidence: bool,
    state_dir: str | None,
    config_path: Path | None,
    as_json: bool,
) -> None:
    """바마다 «왜 이 결정이었나» — 기록된 CP-3 세션의 읽기 전용 점검.

    세션의 producer journal 과 그날 쓴 렌더 트리를 읽어, 바마다 필드값 · 규칙별
    비교식별 통과/실패 · 첫 일치 결정을 내고, tenant durable set 의 증거
    (결정 결과 · 정지 단계와 사유)를 옆에 붙인다. 끝에 규칙별·비교식별로 그
    비교가 거짓이었던 바의 비율을 적는다 — «어느 비교식이 R1 을 몇 % 막았나».

    \b
    Examples:
        sts tos inspect stock-r1-20261110
        sts tos inspect stock-r1-20261110 --from 09:00 --to 10:00
        sts tos inspect stock-r1-20261110 --json
    """
    _ensure_tools_importable()
    from tools.tos_cp3 import inspect_session, status_board

    outcome = inspect_session.run(
        session=session,
        config_path=config_path or status_board.DEFAULT_CONFIG_PATH,
        state_dir=state_dir,
        data_dir=data_dir,
        window_from=window_from,
        window_to=window_to,
        as_json=as_json,
        with_evidence=with_evidence,
    )
    # The two streams stay apart so `--json | jq` gets a document or nothing,
    # never a document with a diagnostic appended (review of #1057, LOW-2).
    click.echo(outcome.stdout, nl=False)
    click.echo(outcome.stderr, nl=False, err=True)
    sys.exit(outcome.exit_code)


@tos_cmd.command("replay")
@click.option("--tree", default=None, help="tenant 트리 이름, 또는 그 경로")
@click.option(
    "--symbol",
    default=None,
    help="종목/월물 코드 (주식 트리는 기본값이 트리의 종목, 선물 트리는 필수)",
)
@click.option(
    "--data-root",
    default=None,
    help="분봉 Parquet 저장소 (gitignore 라 호스트에만 있다 — 예: data/market)",
)
@click.option("--bars-csv", default=None, help="고정본 CSV/CSV.GZ")
@click.option("--from", "window_from", default=None, help="구간 시작 YYYY-MM-DD (포함)")
@click.option("--to", "window_to", default=None, help="구간 끝 YYYY-MM-DD (포함)")
@click.option(
    "--seed-sessions",
    default=None,
    type=int,
    help="앞의 N 세션은 시드로만 쓰고 결정은 내지 않는다",
)
@click.option(
    "--min-bars-per-day",
    default=None,
    type=int,
    help="이보다 얇은 세션은 통째로 버린다",
)
@click.option("--market-open", default=None, help="개장 앵커 HH:MM, 또는 auto")
@click.option(
    "--next-bar-fill-field",
    default=None,
    help=(
        "연구 체결 모델: 봉 t 의 결정을 t+1 봉의 이 발행 필드 값에 체결한다 "
        "(예: open_x100). 없으면 그 봉 가격 전량 체결"
    ),
)
@click.option(
    "--conservative-fill",
    is_flag=True,
    help=(
        "보수 체결 시나리오: 지정가 미체결 · 부분 체결 · 갭 · 재지정을 "
        "config/tos_research.yaml 의 가정으로 돌린다"
    ),
)
@click.option(
    "--golden",
    type=click.Choice(["check", "update"]),
    default=None,
    help="출하 트리 전부를 고정본으로 돌려 커밋된 정답과 대조/갱신",
)
@click.option("--only", multiple=True, help="--golden 과 함께: 이 트리만 (반복 가능)")
@click.option(
    "--runs", "as_runs", is_flag=True, help="결정 구간표만 — 정답과 같은 모양"
)
@click.option("--json", "as_json", is_flag=True, help="JSON 으로 출력")
def tos_replay(
    tree: str | None,
    symbol: str | None,
    data_root: str | None,
    bars_csv: str | None,
    window_from: str | None,
    window_to: str | None,
    seed_sessions: int | None,
    min_bars_per_day: int | None,
    market_open: str | None,
    next_bar_fill_field: str | None,
    conservative_fill: bool,
    golden: str | None,
    only: tuple[str, ...],
    as_runs: bool,
    as_json: bool,
) -> None:
    """과거 분봉 위에서 그 tenant 가 무슨 결정을 냈을지 — 머지 전에 본다.

    tenant 의 ``fields.yaml`` 로 분봉을 평가해 관측 저널 한 벌을 만들고, 출하
    트리를 가짜 계좌로 임시 디렉터리에 렌더해, ``sts tos inspect`` 와 **같은**
    하위 프로세스(``cp3.inspect_session``)로 봉마다 규칙을 다시 평가한다. 출력은
    날짜별 규칙 발화 수 · 결정 구간표 · 가상 손익이다.

    \b
    리플레이가 말하지 않는 것:
      * 신호만 본다 — 승인 · 예약 · venue 한도 · 시간 인정 단계는 지나지 않는다.
      * 포지션을 모른다 — 청산 규칙은 보유 여부와 무관하게 발화한다.
      * 라이브와 필드가 같다는 증명이 아니다 — 그건 기록된 세션의 저널을 같은
        선언으로 다시 돌려 대조하는 `fields_equivalence --session-dir` 의 일이다.
      * 가상 손익은 성과 약속이 아니다 — 체결 가정 · 수수료 0 · 슬리피지 0 이다.

    분봉 원천은 둘이다. ``--data-root`` 는 호스트의 Parquet 저장소(``data/market``,
    gitignore — 실제 분봉은 호스트에서만 읽는다)이고, ``--bars-csv`` 는 커밋된
    **합성** 고정본이다. ``--golden`` 은 그 합성 고정본으로 출하 트리 전부를 돌려
    커밋된 결정 정답과 대조한다 — 저장소가 공개라 시세 데이터는 커밋하지 않는다.

    \b
    Examples:
        sts tos replay --tree cp3-setup-d-stock-005380 --from 2026-09-01 --to 2026-10-08 \\
            --data-root data/market
        sts tos replay --tree cp3-setup-d-long --symbol A05610 \\
            --bars-csv tests/fixtures/tos/replay/bars/A05610.csv.gz
        sts tos replay --golden check
    """
    _ensure_tools_importable()
    from tools.tos_cp3 import replay

    argv: list[str] = []
    for flag, value in (
        ("--tree", tree),
        ("--symbol", symbol),
        ("--data-root", data_root),
        ("--bars-csv", bars_csv),
        ("--from", window_from),
        ("--to", window_to),
        ("--seed-sessions", seed_sessions),
        ("--min-bars-per-day", min_bars_per_day),
        ("--market-open", market_open),
        ("--next-bar-fill-field", next_bar_fill_field),
        ("--golden", golden),
    ):
        if value is not None:
            argv += [flag, str(value)]
    for name in only:
        argv += ["--only", name]
    if conservative_fill:
        argv.append("--conservative-fill")
    if as_runs:
        argv.append("--runs")
    if as_json:
        argv.append("--json")
    sys.exit(replay.main(argv))


@tos_cmd.command("ingest-bars")
@click.option(
    "--sessions-root",
    default=None,
    help="CP-3 세션 루트 (기본: config/tos_status_board.yaml 의 state_dir/cp3-sessions)",
)
@click.option(
    "--data-root",
    default=None,
    help="분봉 Parquet 저장소 (기본: config/storage.yaml 의 market_data.parquet.root)",
)
@click.option("--since", default=None, help="이 거래일부터 YYYY-MM-DD (포함)")
@click.option("--until", default=None, help="이 거래일까지 YYYY-MM-DD (포함)")
@click.option("--write", "do_write", is_flag=True, help="계획의 write 줄을 실제로 쓴다")
@click.option(
    "--init", is_flag=True, help="--data-root 가 아직 저장소가 아니어도 허용한다"
)
@click.option("--json", "as_json", is_flag=True, help="JSON 으로 출력")
def tos_ingest_bars(
    sessions_root: str | None,
    data_root: str | None,
    since: str | None,
    until: str | None,
    do_write: bool,
    init: bool,
    as_json: bool,
) -> None:
    """세션이 쥔 분봉을 과거 저장소로 모은다 — 기본은 dry-run.

    tenant 세션마다 ``producer/market`` 에 과거 저장소와 같은 모양의 Parquet
    트리가 있다(그날의 봉 + 앞선 시드 날들). 같은 코드·날의 사본이 여러 세션에
    있으므로 봉이 가장 많은 것, 같으면 가장 나중 세션의 것을 고른다 — 당일 사본은
    15:19 봉에서 끝나고 종가 단일가 봉은 다음 날 세션의 시드 사본에만 있다.

    저장소가 이미 쥔 하루는 후보가 **그 하루를 담고 있을 때만** 덮는다 — 기존 분이
    전부 후보에 있고 겹치는 분의 OHLCV 가 전부 같아야 한다. 그 위에서 후보가 더
    길면 ``write``, 분 집합이 같으면 ``same``, 기존이 더 긴 상위집합이면
    ``kept_existing`` 이다. 담지 못하거나 어긋나면 ``refused:existing_disagrees``
    로 그 날을 건드리지 않는다(종료코드 2) — 봉 수만 보고 쓰면 어디에도 없는 기존
    분이 사라진다. 같은 분이 두 번 있으면서 값이 어긋나는 사본도 그 날을 통째로
    거부한다. 도는 생산자가 세션 잠금을 쥔 세션은 건너뛴다(``skipped:live``).
    세션에 없는 코드·날은 건드리지 않는다.

    \b
    Examples:
        sts tos ingest-bars
        sts tos ingest-bars --write
        sts tos ingest-bars --since 2026-11-01 --json
    """
    _ensure_tools_importable()
    from tools.tos_cp3 import ingest_session_bars

    argv: list[str] = []
    for flag, value in (
        ("--sessions-root", sessions_root),
        ("--data-root", data_root),
        ("--since", since),
        ("--until", until),
    ):
        if value is not None:
            argv += [flag, str(value)]
    if do_write:
        argv.append("--write")
    if init:
        argv.append("--init")
    if as_json:
        argv.append("--json")
    sys.exit(ingest_session_bars.main(argv))


@tos_cmd.command("perf")
@click.option(
    "--leaf",
    "leaves",
    multiple=True,
    help="읽을 tenant durable-set 잎(반복 가능) — 보관된 잎은 이 방법으로만 읽는다",
)
@click.option(
    "--state-dir",
    default=None,
    help="상태 루트 (기본: config/tos_status_board.yaml 의 state_dir)",
)
@click.option(
    "--config",
    "config_path",
    default=None,
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="상태판 설정 YAML (기본: config/tos_status_board.yaml)",
)
@click.option("--json", "as_json", is_flag=True, help="JSON 으로 출력")
def tos_perf(
    leaves: tuple[str, ...],
    state_dir: str | None,
    config_path: Path | None,
    as_json: bool,
) -> None:
    """종목·날짜별 체결과 손익 — tenant 잎 evidence 만 읽는다.

    종목(= tenant)마다, 거래일마다 체결된 진입·청산 수 · 왕복 수 · 승 수 · 남은
    보유 수량 · 손익을 센다. 손익은 FILL_OBSERVED 의 avg_execution_price —
    브로커의 평균 체결가(원 단위) — 기준이고, 그 키가 없는 체결은 SEND_SEALED 가
    봉인한 주문 지정가로 떨어진다. 어느 기준이 쓰였는지는 출력이 먼저 말한다
    (표의 «*» · JSON 의 pnl_basis). 가격은 지어내지 않는다. 손익은 수수료·세금 전이고,
    왕복·승은 FIFO 로 닫힌 lot 조각마다 센다 — 출력의 «집계 규칙» 문단이 같은 말을 한다.
    집계에 들어가지 않은 체결(부분 체결 · 엔진이 쥐지 않은 브로커 체결 · 취소 보류)은
    «집계 밖» 에 관측된 그대로 나온다.

    \b
    Examples:
        sts tos perf
        sts tos perf --json
        sts tos perf --leaf ~/.local/state/tos/cp3-setup-d-stock-005930-data/archive/005930.stuck-close-20261119
    """
    _ensure_tools_importable()
    from tools.tos_cp3 import perf, status_board

    text, code = perf.run(
        config_path=config_path or status_board.DEFAULT_CONFIG_PATH,
        state_dir=state_dir,
        leaf_paths=tuple(leaves),
        as_json=as_json,
    )
    click.echo(text, nl=False)
    sys.exit(code)


@tos_cmd.command("day")
@click.option("--from", "date_from", default=None, help="구간 시작 YYYY-MM-DD (포함)")
@click.option(
    "--to", "date_to", default=None, help="구간 끝 YYYY-MM-DD (포함, 기본 오늘)"
)
@click.option(
    "--bars-dir",
    default=None,
    help="내보낸 봉 문서 루트 (기본: $TOS_OPERATOR_PROJECTION_DIR) — 청산 규칙의 출처",
)
@click.option(
    "--state-dir",
    default=None,
    help="상태 루트 (기본: config/tos_status_board.yaml 의 state_dir)",
)
@click.option(
    "--config",
    "config_path",
    default=None,
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="상태판 설정 YAML (기본: config/tos_status_board.yaml)",
)
@click.option("--json", "as_json", is_flag=True, help="JSON 으로 출력 (tos-days/1)")
def tos_day(
    date_from: str | None,
    date_to: str | None,
    bars_dir: str | None,
    state_dir: str | None,
    config_path: Path | None,
    as_json: bool,
) -> None:
    """하루 · 구간의 진입 · 청산 · 손익 · 보유 · 미해결을 한 표로.

    tenant 마다 거래일 행과 합계를 내고, 맨 위에 고정 리비전 · 구간 · «깨끗한 날
    n / m» 을 적는다. 깨끗한 날은 부팅이 ok 이고 세션 종료 뒤 보유가 0 이며 미해결이
    없는 날이다. 역할이 카나리아 · 신호만인 tenant 는 전략 합계에서 뺀다.
    서로 다른 전송(KIS_MOCK · SYNTHETIC)의 손익은 더하지 않는다.

    손익은 수수료 · 세금 · 슬리피지 **전**이다 — `sts tos perf` 와 같은 FIFO 집계를
    부르고, 여기서 다시 세지 않는다. 청산을 닫은 규칙은 durable evidence 에 없으므로
    내보낸 봉 문서(`sts tos export-bars`)가 있을 때만 규칙별로 갈린다.

    \b
    Examples:
        sts tos day
        sts tos day --from 2026-12-03 --to 2026-12-09
        sts tos day --json
    """
    _ensure_tools_importable()
    from tools.tos_cp3 import day_report, status_board

    text, code = day_report.run(
        config_path=config_path or status_board.DEFAULT_CONFIG_PATH,
        state_dir=state_dir,
        date_from=date_from,
        date_to=date_to,
        bars_dir=None if bars_dir is None else Path(bars_dir),
        as_json=as_json,
    )
    click.echo(text, nl=False)
    sys.exit(code)


@tos_cmd.command("export-days")
@click.option(
    "--out-dir",
    default=None,
    help="대상 루트 (기본: $TOS_OPERATOR_PROJECTION_DIR — 컨테이너가 읽는 그 디렉터리)",
)
@click.option("--from", "date_from", default=None, help="구간 시작 YYYY-MM-DD (포함)")
@click.option(
    "--to", "date_to", default=None, help="구간 끝 YYYY-MM-DD (포함, 기본 오늘)"
)
@click.option(
    "--state-dir",
    default=None,
    help="상태 루트 (기본: config/tos_status_board.yaml 의 state_dir)",
)
@click.option(
    "--config",
    "config_path",
    default=None,
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="상태판 설정 YAML (기본: config/tos_status_board.yaml)",
)
def tos_export_days(
    out_dir: str | None,
    date_from: str | None,
    date_to: str | None,
    state_dir: str | None,
    config_path: Path | None,
) -> None:
    """구간의 거래 일지를 대시보드가 읽는 JSON 으로 내보낸다.

    `sts tos day --json` 과 **같은** 문서(`tos-days/1`)를
    `<dir>/days/window.json` 에 원자적으로(tmp + rename) 쓴다. `export-symbols` ·
    `export-bars` 와 같은 디렉터리이고, 대시보드 컨테이너는 그 파일을 경로로만 연다.

    \b
    Examples:
        sts tos export-days
        sts tos export-days --from 2026-12-03 --to 2026-12-09 --out-dir /tmp/dry-run
    """
    _ensure_tools_importable()
    from tools.tos_cp3 import day_report, status_board

    sys.exit(
        day_report.main(
            [
                "--export",
                *(["--out-dir", out_dir] if out_dir else []),
                *(["--from", date_from] if date_from else []),
                *(["--to", date_to] if date_to else []),
                *(["--state-dir", state_dir] if state_dir else []),
                "--config",
                str(config_path or status_board.DEFAULT_CONFIG_PATH),
            ]
        )
    )


@tos_cmd.command("export-bars")
@click.argument("session")
@click.option(
    "--out-dir",
    default=None,
    help="대상 루트 (기본: $TOS_OPERATOR_PROJECTION_DIR — 컨테이너가 읽는 그 디렉터리)",
)
@click.option("--data-dir", default=None, help="tenant durable-set 잎")
@click.option(
    "--state-dir",
    default=None,
    help="상태 루트 (기본: config/tos_status_board.yaml 의 state_dir)",
)
def tos_export_bars(
    session: str, out_dir: str | None, data_dir: str | None, state_dir: str | None
) -> None:
    """기록된 세션의 바별 점검을 대시보드가 읽는 JSON 으로 내보낸다.

    `sts tos inspect --json` 과 같은 문서를 `<dir>/bars/<session>.json` 에
    원자적으로(tmp + rename) 쓴다. 대시보드 컨테이너는 그 파일을 경로로만 열고
    `tos`/`tos_runtime` 를 import 하지 않는다 — 컨테이너가 커널 코드도, 0700 상태
    디렉터리도 볼 수 없기 때문이다(export_bars 모듈 docstring 의 네 가지 벽).

    \b
    Examples:
        sts tos export-bars stock-r1-20261110
        sts tos export-bars stock-r1-20261110 --out-dir /tmp/dry-run
    """
    _ensure_tools_importable()
    from tools.tos_cp3 import export_bars

    sys.exit(
        export_bars.main(
            [
                session,
                *(["--out-dir", out_dir] if out_dir else []),
                *(["--data-dir", data_dir] if data_dir else []),
                *(["--state-dir", state_dir] if state_dir else []),
            ]
        )
    )


@tos_cmd.command("export-symbols")
@click.option(
    "--out-dir",
    default=None,
    help="대상 루트 (기본: $TOS_OPERATOR_PROJECTION_DIR — 컨테이너가 읽는 그 디렉터리)",
)
@click.option("--date", "date", default=None, help="YYYY-MM-DD (기본: 오늘 KST)")
@click.option(
    "--state-dir",
    default=None,
    help="상태 루트 (기본: config/tos_status_board.yaml 의 state_dir)",
)
@click.option(
    "--config",
    "config_path",
    default=None,
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="상태판 설정 YAML (기본: config/tos_status_board.yaml)",
)
def tos_export_symbols(
    out_dir: str | None,
    date: str | None,
    state_dir: str | None,
    config_path: Path | None,
) -> None:
    """종목마다 오늘 한 줄을 대시보드가 읽는 JSON 으로 내보낸다.

    종목(= tenant)마다 그날의 매수 · 매도 체결(건수 · 수량 · 마지막 한 건의 가격과
    주문 봉 시각) · TOS 원장이 아는 보유 수량 · 마지막 차단 사유 · 세션 상태를
    `<dir>/symbols/today.json` 에 원자적으로(tmp + rename) 쓴다. 세는 규칙은
    `sts tos perf` 와 `sts tos status` 의 것을 그대로 부른다 — 여기서 다시 세지 않는다.

    보유 수량은 **브로커 잔고 조회가 아니다**. TOS 자신의 증거에서 아직 닫히지 않은
    FIFO lot 이고(`holding_basis`), 화면도 «TOS 기준» 으로 적는다. 이 명령도,
    대시보드도 KIS 를 부르지 않는다.

    \b
    Examples:
        sts tos export-symbols
        sts tos export-symbols --date 2026-11-21 --out-dir /tmp/dry-run
    """
    _ensure_tools_importable()
    from tools.tos_cp3 import export_symbols, status_board

    sys.exit(
        export_symbols.main(
            [
                *(["--out-dir", out_dir] if out_dir else []),
                *(["--date", date] if date else []),
                *(["--state-dir", state_dir] if state_dir else []),
                "--config",
                str(config_path or status_board.DEFAULT_CONFIG_PATH),
            ]
        )
    )


@tos_cmd.command("export-status")
@click.option(
    "--out-dir",
    default=None,
    help="대상 루트 (기본: $TOS_OPERATOR_PROJECTION_DIR — 컨테이너가 읽는 그 디렉터리)",
)
@click.option("--date", "date", default=None, help="YYYY-MM-DD (기본: 오늘 KST)")
@click.option(
    "--state-dir",
    default=None,
    help="상태 루트 (기본: config/tos_status_board.yaml 의 state_dir)",
)
@click.option(
    "--config",
    "config_path",
    default=None,
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="상태판 설정 YAML (기본: config/tos_status_board.yaml)",
)
def tos_export_status(
    out_dir: str | None,
    date: str | None,
    state_dir: str | None,
    config_path: Path | None,
) -> None:
    """한 장 상태판을 대시보드가 읽는 JSON 으로 내보낸다.

    tenant 세션 상태 · 이슈 목록(확인/막힘) · 깨끗한 날 누적 · 상주 paper 세션을
    `<dir>/status/board.json` 에 원자적으로(tmp + rename) 쓴다. 판정은 `sts tos
    status` 의 것을 그대로 쓴다 — 여기서 다시 세지 않는다.

    호스트 경로(state_dir · 달력 경로) · 릴리스 digest · 저장소 커밋은 **싣지
    않는다**. `/tos` 는 Cloudflare Access 뒤에서 인터넷에 열려 있다.

    종료 코드는 `status` 와 다르다 — 막힘이 있어도 0 이다. 막힘 여부는 문서 안의
    `blocked` 가 말한다.

    \b
    Examples:
        sts tos export-status
        sts tos export-status --date 2026-11-25 --out-dir /tmp/dry-run
    """
    _ensure_tools_importable()
    from tools.tos_cp3 import export_status, status_board

    sys.exit(
        export_status.main(
            [
                *(["--out-dir", out_dir] if out_dir else []),
                *(["--date", date] if date else []),
                *(["--state-dir", state_dir] if state_dir else []),
                "--config",
                str(config_path or status_board.DEFAULT_CONFIG_PATH),
            ]
        )
    )


@tos_cmd.command(
    "account-risk",
    add_help_option=False,
    context_settings={"ignore_unknown_options": True},
)
@click.argument("args", nargs=-1, type=click.UNPROCESSED)
def tos_account_risk(args: tuple[str, ...]) -> None:
    """계좌 위험 — 판정 조회와 운영자 기록(쓰기는 기본 dry-run).

    `verdict` 는 계좌 하나의 판정을 한 명령으로 다시 낸다(상태 · 사유 · 수치 · 측정
    공백 · 기록 수). 막힌 판정(`NEW_RISK_DENIED` · `UNKNOWN`)은 `status` 와 같이
    종료코드 1 이다. 아무것도 쓰지 않는다.

    `record` 는 네 종류(MDD 해제 · 원장 밖 청산 · 계좌 초기화 · 지난 날 확인)를 계좌
    별칭마다 추가 전용 JSON Lines 파일 한 개에 한 줄씩 덧붙이고 `records` 가 같은 줄을
    다시 읽는다. 기록은 계좌 번호를 담지 않는다 — 별칭과 그때의 수치뿐이다. 쓰는
    명령은 수치를 **늘 지금** 재고(시각 손잡이가 없다) `--at` 는 `verdict` 에만 있다.

    하위 명령과 옵션은 `tools/tos_cp3/account_risk_records.py` 의 파서가 말한다.
    여기서는 인자를 그대로 넘기므로 `--help` 도 그 파서가 낸다.

    \b
    Examples:
        sts tos account-risk --help
        sts tos account-risk verdict --account stock-mock
        sts tos account-risk verdict --account stock-mock --at 2026-12-09T14:00 --json
        sts tos account-risk records --account stock-mock --faults
        sts tos account-risk record epoch-reset --account stock-mock \\
            --date 2026-12-15 --reason "모의 계좌 초기화"
    """
    _ensure_tools_importable()
    from tools.tos_cp3 import account_risk_records

    sys.exit(account_risk_records.main(list(args)))
