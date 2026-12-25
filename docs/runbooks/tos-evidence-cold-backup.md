# TOS 증거 콜드 백업 런북 — 설정 → 실행 → 검증 → 예약

- 대상: 증거 저장소를 포함한 durable set 다섯 파일의 **검증된 압축 콜드 사본**을 장 마감 뒤 쌓는다.
- 계획: `docs/plans/2026-09-29-tos-evidence-growth-and-purge-plan.md` §2 A3 ·
  운영자 처분 §6.1-1(2026-09-29 「트랙 A = A1 · A2 · A3 모두 착수」) · 착지 §7.1.18.
  그 계획은 2026-11-14 에 은퇴했다 — git 이력에 있다
  (`git log --diff-filter=D -- docs/plans/`). 이 런북이 현행 절차 정본이다.
- 진입점: `tos_runtime` compose CLI 의 `cold-backup` 하위 명령.
- 관련 런북: `docs/runbooks/tos-paper-boot.md`(운영) · `docs/runbooks/tos-paper-boot-history.md` §4-B(수동 1회성
  `backup-set --archive-dir`) · 같은 파일 §4-A(증거 스키마 v1 → v2 마이그레이션).

## 0. 무엇이고 무엇이 아닌가

- **라이브 파일은 읽기만 한다.** 라이브 set 은 어느 경로에서도 쓰이지 않는다. 쌓이는 것은
  트랙 B 가 언젠가 지울 때 전제가 되는 **검증된 원본 사본**이다
  (ADR-002-016 §17 「independently verified snapshot … raw material」).
- **아카이브 · 보고서 · 매니페스트는 지우지 않는다 — 그쪽에는 보존(retention) 손잡이가
  없다.** 누락이 아니라 결정이다: 아카이브는 추가이고, **검증된 콜드 사본을 지우는 것은
  트랙 B** 다(계획 §4 — 전제 B-1…B-5 전부 미충족).
- **비압축 `gen{M}/` 는 설정으로 켤 때만 지운다**(운영자 결정 2026-12-24 · #1445).
  `keep_uncompressed_generations` 가 **없으면 아무것도 지우지 않는다** — 2026-12-24 이전의
  거동 그대로다. 적혀 있으면 `backup_root/gen{M}/` 중 `M <= (이번 실행의 세대 − 그 값)` 인
  것을 지운다. ⚠ 그 값은 **세대 번호의 창**이지 「남는 트리의 개수」가 아니다 — 건너뛴 번호
  (중도 사망한 스냅숏 · §5)나 이미 지운 번호가 있으면 실제로 남는 트리는 그보다 적다.
  **단, 그 세대를 아카이브가 보증할 때만 지운다**: `gen{M}.set.manifest.json` 이 있고,
  `gen{M}.set.tar.xz` 와 `gen{M}.cold-backup.report.json` 이 `archive_dir` 에 있고, 그 보고서가
  읽히고 `generation == M` 이며 `archive_bytes` 가 아카이브의 실제 크기와 같고, **아카이브
  안의 `gen{M}.set.manifest.json` 이 디스크의 그 매니페스트와 바이트 단위로 같을 때**다
  (마지막 조건이 「이 아카이브가 **이 매니페스트로** 만들어졌다」를 말한다 — 크기만으로는
  내용이 다른 같은 크기의 스냅숏을 가르지 못한다 · #1453). 지울 트리 자체도 본다: 이름이
  정확히 `gen{M}` 이어야 하고(`gen01` 은 아니다), 그 안의 항목이 매니페스트가 적은 파일
  이름의 **부분집합**이어야 한다(반쯤 지워진 트리를 마저 지울 수 있도록 「같다」가 아니다).
  하나라도 어긋나거나 트리 안에 심볼릭 링크가 있으면 **남긴다** — 검증된 아카이브가 없는
  세대는 그 밤의 유일한 사본이다. **가장 새 비압축 세대는 남는다**: 다음 밤의 「바뀌지
  않았다」 판정이 그 사본을 읽기 때문이다(그래서 1 미만의 값은 거부된다). 근거: 2026-12-22
  에 호스트 볼륨을 채운 것은 약 327 GiB 의 비압축 `gen{N}/` 였고, **같은 세대**의 검증된
  `.set.tar.xz` 약 21 GiB 가 그 옆에 있었다(#1445). 세대 번호는 매니페스트도 세므로
  `gen{M}/` 를 지워도 번호는 그대로다.
  용량이 차면 답은 여전히 저장공간이지 아카이브 삭제가 아니다(§6).
  ⚠ **지워진 세대는 바로 복원되지 않는다** — `restore-drill` · `restore_set` 은 매니페스트에
  적힌 **비압축 경로**를 읽는다. 아카이브를 먼저 풀어야 한다(§7 끝).
- **바뀌지 않은 set 은 새 세대를 뜨지 않는다**(2026-12-23 · #1445). 라이브 스토어가 마지막
  검증 세대의 사본과 바이트 단위로 같다고 **증명되면** `cold-backup` 은 새 세대를 쓰지 않고
  `cold-backup: unchanged since gen{N} …` 한 줄과 종료코드 0 으로 끝난다. ⚠ 정리 손잡이를
  켰다면 이 경로도 **지운다** — 「아무것도 쓰지 않는다」는 맞지만 「아무것도 하지 않는다」는
  아니다. 그때 그 줄은 `… nothing was written; its report is at … ; pruned uncompressed gen3`
  처럼 섞여 보인다(앞은 **새 세대**를 쓰지 않았다는 말이고, 뒤가 그 밤에 지운 것이다).
  멈춘 잎도 이렇게 정리되고, 실패한 정리가 다음 밤 재시도되는 것도 이 경로다. 증명은 다섯이
  모두 참일 때다: ① 세대 N 의 아카이브 · 보고서 · 매니페스트가 있고 아카이브의 크기가 보고서의
  `archive_bytes` 와 같다 ② 스토어 집합(있다 · 없다)이 매니페스트와 같다 ③ 원본의 `-wal` 이
  없거나 0바이트다(심볼릭 링크는 풀어서 실제 파일 옆을 본다) ④ 스토어마다 비압축 사본과 크기가
  같고, 「원본에서 헤더 세 필드(오프셋 24–27 · 40–43 · 92–95 — SQLite 온라인 백업이 사본 쪽에
  새로 쓰는 파일 변경 카운터 · 스키마 쿠키 · version-valid-for)만 사본의 값으로 바꾼 sha256」 이
  매니페스트의 `file_digest` 와 같다 ⑤ **아카이브 안의 `gen{N}.set.manifest.json` 이 디스크의
  그 매니페스트와 바이트 단위로 같다** — 정리 보증과 같은 대조다(#1455). ⑤ 가 없으면 ①~④ 는
  「라이브 set 이 디스크의 매니페스트와 같다」까지만 말하고, 그 매니페스트로 만들어진 아카이브가
  있다는 말은 하지 못한다(`backup_root` 를 옮기고 손으로 같은 번호를 다시 뜨면 그 틈이 난다).
  ⑤ 는 압축을 풀어야 하므로 ①~④ 를 지난 뒤에만 돈다 — 2026-12-24 호스트 실측으로 닫힌 잎
  일곱의 최신 아카이브 합 **약 34초**(가장 큰 202 MiB 아카이브 10.8초)다.
  하나라도 어긋나거나 **읽지 못하면** 종전대로 새 세대를
  뜬다. 근거 사고: 닫힌 계약월 잎을 밤마다 통째로 다시 떠서(한 밤 10.5 GiB 중 93%) 2026-12-22
  에 호스트 볼륨이 찼다. 원본과 사본이 그 3바이트만 다르다는 것은 잎 넷 · 스토어 19개의
  실측이다(#1445).
  ⚠ **건너뛴 잎에서는 그 밤의 아카이브 단계가 돌지 않는다** — 증거 체인을 커스터디 키로
  다시 검증하는 일과 스키마 판정(`integrity` · `migrate` · `schema` refused)이 그 잎에서는
  나오지 않는다(커스터디 프리플라이트는 그대로 돈다). 받아들인 것이다: 거래일에는
  커스터디 루트마다 그날 쓰인 잎이 같은 키로 아카이브 단계를 지나고(세션이 없는 평일에는
  아무 잎도 지나지 않는다), 닫힌 잎의 보관본은 §7 로 다시 검사한다.
  크기 대조는 잘린 산출물만 잡는다 — 묵은 아카이브의 비트 손상도 §7 의 몫이다.
- **「압축했지만 검증 안 된」 상태는 만들어지지 않는다.** 모든 아카이브는 쓴 직후 되읽어
  압축 해제 → 매니페스트 동일성 → 파일별 digest 대조 → 증거 체인 `verify_or_raise` 까지
  통과해야 최종 이름을 얻는다. 실패하면 `.partial` 을 지우고 종료코드 1 로 끝난다.
- **`backup-set` 은 그대로다.** 대화형 1회성 백업은 종전과 동일하게 쓴다(`tos-paper-boot-history.md`
  §4-B). `cold-backup` 은 그 위에 **설정 기반 좌표 + 자동 세대 + 용량 바닥 + 보고서**를
  얹어 **무인 실행(cron)** 이 가능하게 만든 문이다.

## 1. 전제

1. **런타임이 정지해 있을 것.** `backup_set` 은 다른 프로세스가 연 sqlite 핸들을
   **기계적으로 탐지하지 못한다**(그 함수의 문서화된 전제). cron 으로 돌린다면 그 시각에
   `run` 이 떠 있지 않다는 것을 운영자가 보장해야 한다(§5).
2. **커스터디 루트.** 아카이브의 증거 체인 재검증이 서명 키를 읽는다. 준비는
   `tos-paper-boot-history.md` §1 과 동일하다.
3. **설정 파일 하나**(§2).
4. **분리 워크트리와 래퍼**(§4-2 · §4-3). 손으로 한 번 돌릴 때도 필요하다 — 이 명령은
   공용 체크아웃에서 돌리지 않는다(§4-1). 번호가 뒤에 있을 뿐 §3 보다 **먼저** 만든다.
   ⛔ **2026-10-03 로 대체됨 — 이 호스트에 실재하는 것은 §4-5-1 의 워크트리와 래퍼다**
   (전문은 §4-2 머리). §4-2·§4-3 의 좌표로 만들지 말 것.

## 2. 설정 — `evidence_cold_backup.yaml`

템플릿은 `tos/runtime/config/evidence_cold_backup.example.yaml`, paper 승인 사본은
`config/tos_runtime/paper/evidence_cold_backup.yaml` 이고 **세 경로가 전부 `null`** 이다.
호스트 좌표라 저장소가 알 수 없기 때문이고, 로더는 null 을 기본값으로 메우지 않고
**거부한다** — 짐작한 보관 경로는 콜드 백업이 없는 것보다 나쁘다. 있는 것처럼 보이기 때문이다.

채운 파일은 **저장소 밖**에 둔다. 권장 위치는 커스터디 옆이다:

⚠ **이 호스트에는 그 파일이 이미 채워진 채 있다**(`~/.local/state/tos/paper-ops/evidence_cold_backup.yaml`,
2026-10-03 · §4-5-1). 아래 `cat >` 를 그대로 붙여넣으면 **그것을 덮어쓴다** — 새 호스트를
세울 때의 예시로 읽고, 이 호스트에서는 값만 비교한다.

```bash
OPS=~/.local/state/tos/paper-ops          # 저장소 밖 · 호스트 로컬
mkdir -p "$OPS"
cat > "$OPS/evidence_cold_backup.yaml" <<'YAML'
backup_root: /home/deploy/.local/state/tos/paper-backups
archive_dir: /home/deploy/.local/state/tos/paper-cold
verify_root: /home/deploy/.local/state/tos/paper-verify
minimum_free_bytes: 53687091200     # 50 GiB — 이 호스트의 실제 여유로 정할 것
# xz_preset: 6                      # 생략 = DEFAULT_XZ_PRESET(6)
# keep_uncompressed_generations: 2  # 생략 = 아무것도 지우지 않는다(§0)
host_volume_floor:                  # 생략 = 바깥 볼륨을 재지 않는다(이 호스트에서는 적는다)
  path: /mnt/c                      # ext4.vhdx 가 놓인 Windows 볼륨
  minimum_free_bytes: 53687091200   # 50 GiB (운영자 결정 2026-12-25 · #1445)
YAML
```

- ⛔ **렌더된 설정 디렉터리(`~/.config/tos/paper-config`)에 두지 않는다.**
  `scripts/tos/render_paper_config.py` 는 재렌더 때 그 디렉터리를 저장소 사본으로 **다시
  만든다** — 손으로 채운 값이 사라진다. `--config-dir` 는 그냥 이 운영 디렉터리를 가리킨다.
  이 파일이 이제 그 스크립트의 **원본 트리에 있으므로** 되돌림은 가설이 아니라 확정이고,
  `--check` 도 함께 깨진다 — 근거는 §4-5-1.
- **절대경로만.** `~` 전개도, 상대경로 해석도, 환경변수 치환도 하지 않는다. 전개를 하면
  보관 위치가 「누가 cron 을 돌렸는가」에 달린다.
- 세 경로 전부 **git 워크트리 안 · 라이브 `--data-dir` 안 · 그 위쪽**이면 거부된다.
  마지막 조건이 있는 이유: 콜드 보관소는 무한히 자라는데(아카이브에는 보존이 없다) 라이브
  런타임과 같은 서브트리를 쓰면 보관소가 차는 순간 런타임까지 같이 죽는다.
- `backup_root` 는 `backup-set --dest` 가 쓰고 `run --backup-root` 가 부팅 때 관측하는 그
  트리와 **같은 디렉터리**를 가리켜야 한다 — 세대 번호를 거기서 읽는다.
- 세 경로는 서로 **같거나 중첩될 수 없다**(같은 부모를 공유하는 것은 괜찮다). 중첩하면
  매체 분리가 조용히 무효가 되기 때문이다.
- `minimum_free_bytes` 는 **용량 경보**(계획 §5)다. **셋 모두**에 적용된다 — 같은 장치에
  얹힌 경로는 하나로 묶어 한 번만 센다. `archive_dir` 만 보면 **가장 빨리 자라는 트리**
  (`backup_root`, 비압축)를 놓친다. 기본값이 없다 — 승인되지 않은 한도를 결정된 값처럼
  적지 않는다. 0 도 거부한다(바닥이 아니라 경보를 끄는 값이다). 증가율은 계획 §1 실측으로
  원본 ≈200 MB/일 · 압축 뒤 ≈13 MB/일이다.
  ⚠ 그 수는 **잎이 하루에 자라는 양**이지 보관소가 자라는 양이 아니다. 세대는 전체 사본이라
  비압축 트리는 「그 밤에 새로 뜬 세대 수 × 그 잎의 크기」 로 자란다(2026-12-22 실측: 한 밤
  10.5 GiB · #1445). 2026-12-23 부터 바뀌지 않은 잎은 세대를 뜨지 않으므로(§0) 밤마다 느는
  것은 **그날 쓰인 잎의 전체 사본**이다(같은 날 기준 약 0.85 GiB).
- `keep_uncompressed_generations` 는 **선택**이고, 없으면 **아무것도 지우지 않는다** —
  비압축 트리가 그대로 쌓이던 2026-12-24 이전의 거동이다. 적는 값은 **세대 번호의 창**이다
  (「`이번 세대 − 값`보다 큰 번호는 건드리지 않는다」) — 남는 트리의 **개수**가 아니므로,
  번호가 건너뛰어 있으면 실제로 남는 트리는 그보다 적다. 창 아래의 세대도 **검증된 아카이브가
  그 매니페스트로 보증할 때만** 지워진다. 무엇이 지워지고 무엇이
  남는지(아카이브 · 보고서 · 매니페스트 · 가장 새 비압축 세대는 남는다)는 §0 에 있다.
  ⚠ 이 손잡이는 `minimum_free_bytes` 보다 **늦게** 돈다 — 바닥 미만이어서 거부된 실행은
  정리도 하지 않는다(§6).
- `host_volume_floor` 도 **선택**이고, 없으면 **바깥 볼륨을 재지 않는다**(2026-12-25 이전의
  거동). 적으면 **두 번째 바닥**이 선다 — 이 실행이 파일을 하나도 쓰지 않지만 그 쓰기가
  여유를 깎는 볼륨, 즉 세 루트가 얹힌 파일시스템이 **그 자체로 다른 볼륨 위의 파일**일 때
  (WSL2 의 `ext4.vhdx` · 디스크 이미지 · thin LV) 먼저 차는 쪽이다. 블록은 두 줄이다 —
  `path`(그 볼륨 위의 디렉터리 · **그대로** 잰다. `~` 전개도 상대경로도 없다)와
  `minimum_free_bytes`(바이트 정수 · **strict** 라 따옴표 친 수는 강제변환 없이 거부).
  여유가 그보다 적으면 위 바닥과 **똑같이** 아무것도 쓰기 전에 거부한다.
  - ⛔ **잴 수 없는 경로는 「여유 있음」이 아니라 거부다** — 없는 경로 · 권한 · 닿지 않는
    마운트 전부. 설정이 볼륨을 선언해 놓고 재지 못하는 것은 바닥이 아니라 고장난 경보다.
  - ⛔ **세 루트와 같은 파일시스템이면 거부한다.** 그 장치는 `minimum_free_bytes` 가 이미
    재고 있고, 무엇보다 **마운트되지 않은 마운트 포인트는 평범한 빈 디렉터리**라 그 밑의
    파일시스템(= 안쪽)을 조용히 재게 된다 — 2026-12-22 에 울리지 못한 그 바닥이
    「틀린 장치를 쟀다」는 것이 바로 이 이슈(#1445)다.
  - 보고서(`free_space_before/after` · `free_bytes_below_minimum_after`)에는 **싣지 않는다** —
    그 항목들은 `minimum_free_bytes` 한 바닥에 대한 판정이고, 다른 바닥의 측정을 같은 자리에
    섞으면 그 불리언이 틀린 값을 말하게 된다. 이 바닥의 기록은 거부 문구(여유 · 바닥 · 경로)다.

## 3. 실행

⛔ **2026-10-03 로 대체됨 — 이 호스트의 수동 실행은 §4-5-1 의 래퍼로 한다**
(전문은 §4-2 머리). 아래 `~/.local/state/tos/ops/cold-backup.sh` 는 **존재하지 않는
파일**이고, 그대로 치면 셸이 127 로 끝난다. 실제 명령은 이것이다 — cron 과 **같은**
래퍼이고, 손으로 돌릴 때도 같은 가드를 지난다:

```bash
~/.config/kis-probes/cold-backup-nightly.sh            # 실제 대상(상주 paper data dir)
COLD_NOTIFY=0 ~/.config/kis-probes/cold-backup-nightly.sh --selftest   # 통지 없이 점검만
```

아래 문단은 **왜** 공용 체크아웃에서 돌리지 않는가의 근거로 남긴다.

⛔ **공용 체크아웃(`/home/deploy/project/kis_unified_sts`)에서 돌리지 않는다.** 손으로 한 번
돌릴 때도 마찬가지다 — 병렬 레인이 그 체크아웃의 브랜치를 수시로 바꾸므로, 실 paper durable
set 과 커스터디 키를 **리뷰 전 코드**로 건드리게 된다(이유는 §4-1, 선례는 #793). 먼저 §4-2 의
분리 워크트리를 만들고, 그 다음 **§4-3 의 래퍼를 직접 실행**한다:

```bash
~/.local/state/tos/ops/cold-backup.sh                  # ⛔ 이 호스트에는 없는 파일이다
```

래퍼가 워크트리의 detached·clean 상태를 확인하고 커밋 SHA 를 찍은 뒤 실제 명령을 돈다.
좌표를 바꿔 한 번만 다르게 돌려야 한다면 래퍼를 복사해 고치고, **`cd` 대상은 여전히
워크트리**로 둔다:

```bash
WT=~/.local/state/tos/ops-worktree
cd "$WT"
PYTHONPATH="$WT/tos/src:$WT/tos/runtime/src" \
  /home/deploy/project/kis_unified_sts/.venv/bin/python -c \
  'import sys;from tos_runtime.compose.cli import main;sys.exit(main(sys.argv[1:]))' \
  cold-backup \
  --data-dir ~/.local/state/tos/paper-data/<종목> \
  --config-dir ~/.local/state/tos/paper-ops/leaves/<종목> \
  --custody-root ~/.local/state/tos/paper-custody
```

⚠ `--data-dir` 는 **잎**(`paper-data/<종목>`)이지 부모가 아니다 — 부모 바로 밑에는 스토어가
없다(2026-10-04 · `tos-paper-boot.md` §7.2). `--config-dir` 도 그 잎의 파생 설정 디렉터리다
(§4-5-4). 손으로 한 잎만 돌릴 때 **기준 설정 디렉터리(`paper-ops`)를 그대로 넘기면** 잎들이
공유하는 옛 루트에 세대 번호를 하나 쓰고, 그 뒤 야간 래퍼가 그 잎에서 만드는 세대와 번호가
갈린다. 야간에는 래퍼가 잎을 순회하므로 이 명령을 손으로 돌릴 일은 §5 의 조치뿐이다.

(인터프리터는 기본 체크아웃의 `.venv` 지만 `PYTHONPATH` 가 **절대경로로 워크트리**를 가리킨다
— 그러지 않으면 코드가 어느 트리에서 왔는지 알 수 없다.)

성공 출력은 stdout 한 줄이고 **모양**은 이렇다 — 아래 숫자와 멤버 수는 **실측이 아니라
자리표시자**다(바이트는 데이터에, 멤버 수는 그 data dir 에 `composite_state`/`marketfeed` 가
있는지에 달린다. §7.1.4 의 실 커스터디 왕복에서는 멤버가 **4** 였다 — 그 런타임이 composite 를
한 번도 쓰지 않았기 때문이다):

```
cold-backup: archived gen1 to <archive_dir>/gen1.set.tar.xz (<N> -> <M> bytes),
             read back and verified: <K> file digest(s) + evidence chain; report at
             <archive_dir>/gen1.cold-backup.report.json
```

바뀐 것이 없을 때의 출력도 stdout 한 줄 · 종료코드 0 이다(§0). 세대 번호는 늘지 않고
아무것도 쓰이지 않는다:

```
cold-backup: unchanged since gen<N> — <K> store file(s) are byte-identical to that verified
             generation, so no new generation was taken and nothing was written; its report
             is at <archive_dir>/gen<N>.cold-backup.report.json
```

- **세대는 자동이다.** `backup_root` 의 최고 세대 다음을 쓴다. 그래서 N 번째 cron 실행의
  명령줄이 첫 번째와 **글자 그대로 같다**(`backup-set` 은 `--generation` 을 손으로 올려야 했다).
- 보고서 `gen{N}.cold-backup.report.json` 이 아카이브 옆에 남는다. 세대·경로·압축 전후
  바이트·검증된 멤버 목록·체인 검증 여부·**파일시스템별 여유 공간(전/후, 장치 단위로 묶음)**·
  용량 바닥·바닥 미만 여부를 적는다.
- **보고서는 증거 행이 아니다.** 라이브 저장소는 닫혀 있어야 하고 바이트가 움직이면 안 되므로
  이 명령은 증거 체인에 append 하지 않는다. 운영 사실이 증거로 들어가는 기존 경로는
  **부팅 시 관측**(`compose/_operations_wiring._observe_backup` → `BACKUP_SET_OBSERVED`)
  하나뿐이고, 그 관측기에게 이 보고서까지 읽히는 것은 후속 과제로 등재했다(계획 §7.1.18).

## 4. 예약 — cron (데몬 없음 · **분리 워크트리에서만**)

데몬을 추가하지 않았다. 이 명령은 라이브 디렉터리에서 아무것도 열지 않고, 아무것도 붙들지
않으며, 끝나면 종료한다. 필요한 것은 crontab 한 줄이다 — 다만 **공용 체크아웃에서 돌리면
안 된다.**

### 4-1. 왜 공용 체크아웃이면 안 되는가

이 호스트의 공용 체크아웃(`/home/deploy/project/kis_unified_sts`)은 **병렬 레인이 수시로
브랜치를 바꾼다.** 17:50 에 어떤 레인이 피처 브랜치로 바꿔 두면 18:00 의 cron 은 **그
브랜치의 리뷰 전 코드**로 실 paper durable set 과 커스터디 키를 건드린다. 같은 규칙이 이미
프로브에 적용돼 있다 — `tools/broker_probes/runners/run_p_ca.sh` 와 프로젝트 메모리
「프로브는 분리 워크트리(origin/main)에서만」(#793 HIGH). 무인 실행은 프로브보다 더
그렇다: 아무도 보고 있지 않다.

### 4-2. 운영 워크트리 하나 만들기 (1회)

⛔ **2026-10-03 로 대체됨 — 실제 래퍼·cron 줄은 §4-5-3·§4-5-4 다.** 아래 §4-3 의 래퍼
(`~/.local/state/tos/ops/cold-backup.sh`)와 §4-2 의 워크트리(`~/.local/state/tos/ops-worktree`)는
**이 호스트에 만들지 않았다.** 아래 §4-4 의 cron 줄을 그대로 넣으면 없는 파일을 불러
**종료코드 127 로 조용히** 끝난다(리다이렉트가 그 줄마저 로그로 보낸다). 둘 다 cron 에
넣지 말 것 — §4-3 쪽 래퍼에는 **flock 도 텔레그램 경로도 없다.** **§4-2 · §4-3 · §4-4 세 절**은 설계 근거
(왜 분리 워크트리인가 · 왜 가드가 cron 줄이 아니라 래퍼에 있는가)로 읽는다. 같은 이유로
§1 전제 4 와 §3 의 수동 실행 경로도 대체됐다.

```bash
WT=~/.local/state/tos/ops-worktree
git -C /home/deploy/project/kis_unified_sts fetch -q origin
git -C /home/deploy/project/kis_unified_sts worktree add --detach "$WT" origin/main
```

- **detach 다.** 브랜치가 아니므로 누가 체크아웃을 옮겨도 이 트리는 움직이지 않는다.
- **`.venv` 는 만들지 않는다.** 분리 워크트리에 설치하지 않는 것이 이 저장소의 규율이고,
  인터프리터는 기본 체크아웃의 `.venv` 를 쓴다(아래 래퍼가 `PYTHONPATH` 로 **코드는
  워크트리에서** 읽게 강제한다 — 같은 함정을 `run_p_ca.sh` 가 이미 다룬다).
- 갱신은 **의도적으로만**: `git -C "$WT" fetch -q origin && git -C "$WT" checkout -q --detach origin/main`.
  오래된 채로 두는 것은 결함이 아니다 — 무인 작업이 리뷰된 코드에 고정돼 있다는 뜻이다.

### 4-3. 래퍼 (가드가 cron 줄이 아니라 여기에 있다)

⛔ **2026-10-03 로 대체됨 — 실제 래퍼·cron 줄은 §4-5-3·§4-5-4 다** (전문은 §4-2 머리).

```bash
cat > ~/.local/state/tos/ops/cold-backup.sh <<'SH'
#!/bin/sh
set -eu
WT=$HOME/.local/state/tos/ops-worktree
PY=/home/deploy/project/kis_unified_sts/.venv/bin/python   # 기본 체크아웃의 인터프리터

# 분리 상태가 아니면(= 브랜치 위면) 돌지 않는다. `symbolic-ref -q HEAD` 는 브랜치에서
# 성공하고 detached 에서 실패한다.
if git -C "$WT" symbolic-ref -q HEAD >/dev/null; then
  echo "cold-backup: refusing — $WT is on a branch, not detached" >&2; exit 1
fi
if [ -n "$(git -C "$WT" status --short)" ]; then
  echo "cold-backup: refusing — $WT is dirty" >&2; exit 1
fi
echo "cold-backup: worktree $WT at $(git -C "$WT" rev-parse HEAD)"

cd "$WT"
PYTHONPATH="$WT/tos/src:$WT/tos/runtime/src" "$PY" -c \
  'import sys;from tos_runtime.compose.cli import main;sys.exit(main(sys.argv[1:]))' \
  cold-backup \
  --data-dir "$HOME/.local/state/tos/paper-data/<종목>" \
  --config-dir "$HOME/.local/state/tos/paper-ops/leaves/<종목>" \
  --custody-root "$HOME/.local/state/tos/paper-custody"
SH
chmod 700 ~/.local/state/tos/ops/cold-backup.sh
```

`PYTHONPATH` 가 **절대경로로 워크트리를 가리킨다** — 인터프리터는 다른 트리에서 오므로,
그러지 않으면 가드가 「검증한」 트리와 **실제로 실행된 코드**가 달라질 수 있다
(`run_p_ca.sh` 의 같은 함정 주석 참조). 워크트리 커밋 SHA 를 매 실행 첫 줄에 찍는 것은
**기록**이고, 앞의 두 거부가 **방지**다.

### 4-4. crontab

⛔ **2026-10-03 로 대체됨 — 실제 래퍼·cron 줄은 §4-5-3·§4-5-4 다** (전문은 §4-2 머리).

```cron
CRON_TZ=Asia/Seoul
# 평일 18:00 KST — 런타임을 정지시킨 뒤에 돈다(§1 전제 1).
0 18 * * 1-5 $HOME/.local/state/tos/ops/cold-backup.sh >> $HOME/.local/state/tos/cold-backup.log 2>&1
```

- `CRON_TZ=Asia/Seoul` 는 이 저장소의 비협상 규칙이다(전역 메모리 「Cron 은 CRON_TZ=Asia/Seoul」).
- **시각은 「장 마감 뒤」가 아니라 「런타임 정지 뒤」로 고른다.** 선물 주간 세션은 15:45 KST 에
  끝나지만, 중요한 것은 sqlite 핸들이 전부 닫혔는가다. 18:00 은 그 여유를 둔 값이고,
  정지 절차가 바뀌면 이 줄도 같이 바꾼다. 런타임이 아직 떠 있으면 스냅숏이
  `snapshot failed — OperationalError: database is locked` 한 줄로 끝난다(§5) — 조용히
  반쪽짜리 백업을 만들지 않는다.
- 종료코드 0 = 아카이브가 존재하고 되읽혔고 전 멤버 digest 가 매니페스트와 일치했고 증거
  체인이 재검증됐다 — **또는**(2026-12-23 부터) 라이브 set 이 그렇게 검증된 마지막 세대와
  바이트 단위로 같아 새 세대를 뜨지 않았다(§0). 그 밖은 1 이고 stderr **한 줄**이 어느
  단계에서 무엇이 일어났는지 말한다(§5). **traceback 은 나오지 않는다.**

## 4-5. 호스트 배선 — 설정 · cron · 래퍼 · 아침 확인

> 2026-11-20 에 이 절의 **활성화 기록**(2026-10-03/04 의 호스트 인벤토리 · 운영자 결정 서사 ·
> 사본 전 구간 증명 · 래퍼 판본 대조)을 지웠다. 남긴 것은 **지금 돌고 있는 배선**과 그것을
> 읽는 법뿐이다. 지운 내용은 git 이력에 있다:
> `git log --diff-filter=D -- docs/runbooks/tos-evidence-cold-backup.md`.

### 4-5-1. 호스트 배선 (지금)

| 무엇 | 경로 | 모드 | 비고 |
|---|---|---|---|
| 인스턴스 설정(**기준**) | `<COLD_CONFIG_DIR>/evidence_cold_backup.yaml` (기본 `~/.local/state/tos/paper-ops/`) | `600` | **유일한 원본.** 래퍼는 읽기만 하고, 잎마다 파생 설정을 여기서 만든다 |
| 잎별 파생 설정 | `<COLD_CONFIG_DIR>/leaves/<잎>/evidence_cold_backup.yaml` | `700`/`600` | **실행마다 다시 만든다.** 손으로 고치면 다음 실행이 지운다 |
| 콜드 루트 | 기준 설정의 세 경로가 공유하는 **부모** | `700` | 스크립트에 적지 않는다 — 래퍼가 설정에서 읽는다. 잎마다 `<잎>/{backups,archives,verify}` |
| 커스터디 루트 | `~/.local/state/tos/paper-custody` | `700` | 없으면 프리플라이트가 `custody refused` 로 끊는다. 래퍼는 **읽기만** 하므로 잎마다 가르지 않는다 |
| 락 파일 | `~/.config/kis-probes/cold-backup-nightly.lock` | `644` | `flock -n` 의 대상. 내용은 쓰지 않는다 |
| 통지 자격증명 | 저장소 `.env` 의 `TELEGRAM_BRIEFING_BOT_TOKEN` · `TELEGRAM_BRIEFING_CHAT_ID` | — | 래퍼가 **그 두 줄만** 읽는다. 없으면 실행은 계속되고 통지만 빠진다 |
| 분리 워크트리 | `~/.local/state/tos/measure/wt-cold` | — | detached `origin/main`. 래퍼가 매 실행 맞춘다 |
| 야간 래퍼 | `~/.config/kis-probes/cold-backup-nightly.sh` | `700` | sha256 **`abfb70a1c311fc442cff27ab0c01180eae1b15c111b2c2ed4963cd5b50640fa5`** (2026-12-23 실측 · 설치 파일의 수정 시각 2026-11-22 · 잎 순회 + `umask 077` + 주식 종목코드 잎 판 — 2026-11-20 실측값 `e7579803…` 은 그 앞 판이다). 래퍼가 매 실행 **첫 줄**에 자기 sha256 을 찍는다 — 이 값과 다르면 호스트 파일이 이 문서보다 새것이거나 그 반대다 |
| 래퍼 로그 | `<COLD_LOG>` (기본 `~/.local/state/tos/cold-backup.log`, tenant 별로 다름) | `600`/`644` | 래퍼가 소유한다 |
| cron 로그 | `…cron.log` | **`664`** | cron 의 셸이 `>>` 로 래퍼보다 **먼저** 여는 파일이라 래퍼의 `umask 077` 이 닿지 않는 유일한 산출물이다. 래퍼 줄(경로·수·sha)만 담기고 좌표는 없다. **비어 있거나 어제 날짜에서 멈춰 있으면 cron 이 뜨지 않은 것**이고, rc 2 ABORT 의 stderr 한 줄이 남는 유일한 자리도 여기다 |
| 대상 — **부모** | `<COLD_DATA_DIR>` | `700` | 래퍼는 이 밑의 **`A0####` 디렉터리만** 잎으로 센다 |
| 대상 — **잎** | `<COLD_DATA_DIR>/<종목>` | `700` | 잎마다 `cold-backup` 한 번. 잎이 아닌 항목은 거부하지 않고 ⚠ 줄로 텔레그램 본문에 실린다 |
| ⛔ **이것이 아니다** | `~/.config/tos/paper-config/evidence_cold_backup.yaml` | `644` | 렌더가 만든 **all-null 쌍둥이**. 로더가 둘을 구별하는 수단은 `--config-dir` 하나뿐이다 |

⛔ **설정을 `~/.config/tos/paper-config` 에 두지 않는다** — §2 가 금지한 바이고, 그 파일이
`scripts/tos/render_paper_config.py` 의 원본 트리(`config/tos_runtime/paper/`)에 있기
때문이다. 거기에 손으로 채운 파일을 두면 두 가지가 **조용히** 일어난다:

1. 재렌더가 디렉터리를 통째로 갈아끼운다(`_publish` 가 이전 렌더를 옮긴 뒤 `rmtree`).
   채운 값이 저장소의 all-null 사본으로 **되돌아가고**, 그 다음 cron 은
   「`minimum_free_bytes` is still null」로 거부한다 — 아무도 아무것도 바꾸지 않았는데.
2. `--check` 는 렌더 디렉터리를 원본과 줄 단위로 대조하므로 채운 줄이 거부된다.

로더는 어느 경로도 하드코딩하지 않는다 — `<--config-dir>/evidence_cold_backup.yaml` 을 읽을
뿐이므로 위치는 순전히 래퍼의 인자다.

⚠ **단일 장치 배치.** 세 보관 경로와 라이브 data dir 이 전부 같은 파일시스템에 있다.
`_free_space` 는 `st_dev` 로 묶으므로 세 루트의 바닥 검사가 **한 번의 측정**으로 축약된다
(보고서의 `free_space_*` 항목이 하나뿐인 이유다 — 세 개의 독립된 여유처럼 읽지 말 것).
그리고 §6 이 권하는 「오래된 아카이브를 **다른 매체로** 옮긴다」에 쓸 매체가 이 호스트에는
없다 — 바닥이 울리면 할 수 있는 것은 저장공간을 늘리는 쪽뿐이다.

⚠ **그 파일시스템은 Windows 볼륨 위의 `ext4.vhdx` 다(WSL2) — `minimum_free_bytes` 는 그
바깥을 보지 못한다.** 바닥은 WSL 쪽 여유만 재고, 먼저 차는 것은 vhdx 가 놓인 호스트 볼륨이다.
2026-12-22 22:05 에 그 볼륨이 차서 WSL 전체가 내려갔고(WSL 쪽 여유 253G · 호스트 볼륨 여유
4 GB) 이 바닥은 울리지 않았다(#1445). vhdx 는 지운 자리를 돌려주지 않고, Windows 복원 지점이
살아 있는 동안에는 vhdx 가 늘지 않아도 **WSL 안의 쓰기가 호스트 볼륨을 거의 1:1 로 깎는다**
(2026-12-23 실측 · 같은 이슈).

그 볼륨의 바닥은 이제 이 도구에 있다 — §2 의 `host_volume_floor` 다. 이 호스트의 값은
**`path: /mnt/c` · `minimum_free_bytes: 53687091200`(50 GiB · 운영자 결정 2026-12-25)** 이고,
기준 설정 여섯(tenant 별 `<COLD_CONFIG_DIR>/evidence_cold_backup.yaml`)에 그 블록을 넣으면
그날 밤 실행부터 선다. 키가 없는 설정은 지금과 바이트 단위로 같게 돈다(= 바깥 볼륨을 재지
않는다). 래퍼 · cron 은 건드리지 않는다 — 잎별 파생 설정을 만드는 `awk` 는 **1열 고정 세
경로 키만** 치환하고 들여쓴 줄은 손대지 않으므로 이 블록은 그대로 실려 가고, 「세 줄만
다름」 대조도 그대로 통과한다(2026-12-25 확인 · §4-5-4).
⚠ 넣기 전까지는 종전대로 18:00 전에 `df -h /mnt/c` 를 사람이 본다.

### 4-5-2. 두 전제 — 바닥 값의 단위와 「런타임이 멎었다」

**(1) `minimum_free_bytes` 는 바이트 정수만 받는다.** `_require_free_bytes` 는 `int` 가
아니면 거부하고(`bool` 도 거부), `<= 0` 도 거부하며, 값을 `shutil.disk_usage(...).free` 와
**그대로** 비교한다. 접미사도, 단위 문자열도, 실수도 없다. 배포값 `53687091200` 은
**50 GiB**(50 × 1024³)이고 십진 GB 로는 53.69 GB 다 — 두 수를 설정 파일에도 함께 적어 둔다.

**(2) 대상은 데이터 부모 밑의 계약월 잎(`A0####`)이다** — 부모를 그대로 `--data-dir` 로
넘기면 스토어가 하나도 없는 트리를 뜬다(§4-5-4). 잎은 **그 잎의 첫 세션 genesis 가**
만들고, genesis 가 증거 저장소를 곧장 v2 로 만들므로 아래 v1 전제는 이 대상에 해당하지
않는다.

⛔ **「런타임이 멎었다」는 이 문서가 보증할 수 있는 것이 아니다 — 운영자의 의무다.**
§1 전제 1 과 §4-4 가 말하는 기준은 「장 마감 뒤」가 아니라 **「런타임 정지 뒤」**이고,
`backup_set` 은 다른 프로세스가 연 sqlite 핸들을 **기계적으로 확인하지 못한다**(그 함수의
문서화된 전제). 18:00 이라는 시각은 정지(~15:45)에 여유를 둔 간격일 뿐이다. 정지 절차나
시각이 바뀌면 cron 줄도 같이 바꾼다. 매일 밤 실제로 닫혔는지는 사람이 본다:

```bash
fuser -v <COLD_DATA_DIR>/*/*.sqlite3   # 비어 있어야 한다 (잎 한 단계 아래)
```

래퍼가 같은 검사를 실행 직전에 돌리지만(§4-5-4), 그것은 **한쪽 방향만** 말한다 — 열려
있는 것이 보이면 멈추고, 조용히 통과하는 것은 **증명이 아니다.** 런타임이 아직 떠 있으면
스냅숏이 `snapshot failed — OperationalError: database is locked` 한 줄로 끝난다(§5).

⚠ **증거 스키마가 v1 인 옛 corpus 를 대상으로 고를 때.** `EVIDENCE_SCHEMA_VERSION` 이 2 이
므로 아카이브의 체인 재검증이 거부하고, 현 코드는 그것을 판정 접두로 말한다:

```
cold-backup: migrate refused — evidence: on-disk schema user_version=1 is BEHIND this code's schema_version=2 — run the operator `migrate` CLI (tos_runtime.operations.schema_migrations.apply_migrations) before booting; boot never auto-applies a migration
```

그 경우에는 `docs/runbooks/tos-paper-boot-history.md` §4-A 의 `migrate` 절차를 **그 corpus
에** 먼저 돌려야 한다. ⚠ 이때 **비압축 스냅숏은 이미 떠 있다** — 그 세대의 백업은
완전하고 잃은 것은 압축본뿐이며, `gen{N}.verify` 가 거부 원인의 증거로 남는다. 다음 실행은
그 번호를 **건너뛴다**.

### 4-5-3. cron 등재 (crontab 주석이 이 절을 가리킨다)

등재된 줄 — 세 tenant 가 **같은 래퍼를 환경변수로 겨눠** 20분 간격으로 돈다. 기본값은
상주 paper 좌표이므로 첫 줄만 환경변수가 없다:

```cron
CRON_TZ=Asia/Seoul
0  18 * * 1-5 $HOME/.config/kis-probes/cold-backup-nightly.sh >> $HOME/.local/state/tos/cold-backup.cron.log 2>&1 # cold-backup-nightly
20 18 * * 1-5 COLD_DATA_DIR=$HOME/.local/state/tos/cp3-setup-d-long-data COLD_CONFIG_DIR=$HOME/.local/state/tos/cp3-setup-d-long-ops COLD_TARGET_BORN_ON=2026-10-15 COLD_LOG=$HOME/.local/state/tos/cold-backup-cp3-long.log $HOME/.config/kis-probes/cold-backup-nightly.sh >> $HOME/.local/state/tos/cold-backup-cp3-long.cron.log 2>&1 # cold-backup-cp3-long
40 18 * * 1-5 COLD_DATA_DIR=$HOME/.local/state/tos/cp3-setup-d-short-data COLD_CONFIG_DIR=$HOME/.local/state/tos/cp3-setup-d-short-ops COLD_TARGET_BORN_ON=2026-10-23 COLD_LOG=$HOME/.local/state/tos/cold-backup-cp3-short.log $HOME/.config/kis-probes/cold-backup-nightly.sh >> $HOME/.local/state/tos/cold-backup-cp3-short.cron.log 2>&1 # cold-backup-cp3-short
0 19 * * 1-5 COLD_DATA_DIR=$HOME/.local/state/tos/cp3-setup-d-stock-005930-data COLD_CONFIG_DIR=$HOME/.local/state/tos/cp3-setup-d-stock-ops COLD_CUSTODY_ROOT=$HOME/.local/state/tos/cp3-setup-d-stock-custody COLD_TARGET_BORN_ON=2026-11-20 COLD_LOG=$HOME/.local/state/tos/cold-backup-stock-005930.log $HOME/.config/kis-probes/cold-backup-nightly.sh >> $HOME/.local/state/tos/cold-backup-stock-005930.cron.log 2>&1 # cold-backup-stock-005930
5 19 * * 1-5 COLD_DATA_DIR=$HOME/.local/state/tos/cp3-setup-d-stock-000660-data COLD_CONFIG_DIR=$HOME/.local/state/tos/cp3-setup-d-stock-000660-ops COLD_CUSTODY_ROOT=$HOME/.local/state/tos/cp3-setup-d-stock-000660-custody COLD_TARGET_BORN_ON=2026-11-20 COLD_LOG=$HOME/.local/state/tos/cold-backup-stock-000660.log $HOME/.config/kis-probes/cold-backup-nightly.sh >> $HOME/.local/state/tos/cold-backup-stock-000660.cron.log 2>&1 # cold-backup-stock-000660
10 19 * * 1-5 COLD_DATA_DIR=$HOME/.local/state/tos/cp3-setup-d-stock-005380-data COLD_CONFIG_DIR=$HOME/.local/state/tos/cp3-setup-d-stock-005380-ops COLD_CUSTODY_ROOT=$HOME/.local/state/tos/cp3-setup-d-stock-005380-custody COLD_TARGET_BORN_ON=2026-11-20 COLD_LOG=$HOME/.local/state/tos/cold-backup-stock-005380.log $HOME/.config/kis-probes/cold-backup-nightly.sh >> $HOME/.local/state/tos/cold-backup-stock-005380.cron.log 2>&1 # cold-backup-stock-005380
```

- ⚠ **`CRON_TZ=Asia/Seoul` 은 실행 줄보다 앞에 와야 한다.** cron 의 환경 설정은 뒤따르는
  줄에만 적용되므로 순서가 뒤집히면 KST 가 아니라 시스템 TZ 로 돈다 — 모양이 아니라 동작의
  문제다.
- **주식 MOCK tenant(005930 · 000660 · 005380)는 19:00 · 19:05 · 19:10** 에 돈다(운영자
  2026-11-22 「백업 추가해」). 세 가지가 선물 줄과 다르다: ① **`COLD_CUSTODY_ROOT` 를 tenant
  별 커스터디로** 준다 — 기본값 `paper-custody` 로는 증거 체인 재검증이 `contract ⑤ — replay
  mismatch` 로 거부된다(11-22 첫 실행 실측). ② 잎 이름이 KRX 6자리 종목코드다(아래 «잎을
  열거한다»). ③ 부모 밑의 `archive/`(장중 재시작이 옮긴 은퇴 잎)는 잎도 경고 대상도 아니다.
  첫 실행 11-22: 세 잎 모두 gen1 OK(약 1.6 MB → 90 KB, 5 파일 다이제스트 + 증거 체인).
- 새 tenant 를 더할 때는 **`COLD_TARGET_BORN_ON` 을 그 잎의 genesis 날짜로** 적는다. 그
  날짜 전에는 「대상 없음」이 `PRE-GENESIS` rc 0 이고, 그 날부터는 같은 부재가 `refused`
  rc 1 이다(§4-5-4).
- **종료코드 0 의 이유는 「메일이 쌓이지 않게」가 아니다.** 리다이렉트가 stdout·stderr 를
  둘 다 파일로 보내므로 cron 은 어떤 종료코드에서도 메일을 보내지 않는다. 이유는 종료코드
  위생이다 — 「대상이 아직 없다」는 고장이 아니므로 0 이어야 한다. **경보 경로는 텔레그램
  하나뿐**이고, 그것이 §4-5-6 의 아침 확인이 필요한 이유다.
- §4-4 의 권장 블록과 **같은 것은 시각뿐이다**(그 절의 ⛔ 참조).

### 4-5-4. 래퍼가 하는 일 (`~/.config/kis-probes/cold-backup-nightly.sh`)

- `flock -n` — 겹치면 뒤에 온 쪽이 기다리지 않고 비켜난다(겹치면 둘이 같은 세대를
  할당받아 하나가 산출물 충돌로 거부된다). **비켜날 때도 텔레그램 한 줄을 보낸다** —
  비켜난 밤은 백업이 돈 밤이 아닌데, 조용히 0 으로 끝내면 「매일 밤 돌고 있다」와
  「매일 밤 비켜나고 있다」가 통지에서 똑같이 생긴다.
- `git fetch` 에 **`timeout 120`** 을 건다. 없으면 매달린 fetch 하나가 락을 쥔 채 남아
  그 다음 밤부터 **매일** SKIP 이 된다 — 한 번의 고장이 일정 전체를 조용히 멈추는 모양이다.
  시간 초과는 `refused` 다.
- `~/.local/state/tos/measure/wt-cold` 를 **detached `origin/main`** 으로 맞춘다. 갈아타기
  **전에** 브랜치 위인지·더티인지 보고(둘 다 거부), 갈아탄 **뒤에** 다시 본다. 매 실행
  **첫 줄**에 **래퍼 자신의 sha256**(§4-5-1 표와 대조)을 찍는다. **워크트리 커밋 SHA 는
  둘째 줄이 아니다** — 아래 `fuser` 줄 뒤에 오고, 실행이 거기까지 **도달한 경우에만**
  찍힌다(좌표 거부로 끝난 밤에는 아예 없다). 인터프리터는 주 체크아웃의 `.venv` 지만
  (`[ -x ]` 로 먼저 확인한다) `PYTHONPATH` 가 절대경로로 워크트리를 가리킨다(§4-3 의 같은
  함정).
  ⚠ §4-2 는 워크트리 갱신을 「의도적으로만」 하라고 적는다. 이 래퍼는 매 실행
  `origin/main` 으로 맞춘다 — 지키려는 것(무인 실행이 리뷰 전 코드에 닿지 않는다)은 같고,
  `origin/main` 을 **명시적으로** 체크아웃하는 쪽이 오래된 채 두는 것보다 강한 보장이다.
- **잎을 열거한다**(2026-10-04 · 운영자 결정 「계약월마다 durable set 하나」). `COLD_DATA_DIR`
  (기본 `~/.local/state/tos/paper-data`)은 **부모**이고 그 바로 밑에는 스토어가 없다 — 부모를
  그대로 `--data-dir` 로 넘기면 스토어가 하나도 없는 트리를 뜬다. 그래서 래퍼는 부모 밑의
  디렉터리 중 이름이 `A0[0-9][0-9][0-9][0-9]`(선물 계약월) 또는 `[0-9]{6}`(주식 종목코드, 2026-11-22) 인 것만 **잎**으로 세고 — `archive` 는 조용히 건너뛰고 —(글로브가 이름 전체에
  맞아 길이까지 고정된다 — `A056100` 은 잎이 아니다), 그 밖의 항목(파일 · 다른 이름의
  디렉터리 · 숨은 항목)은 **거부하지 않고 세어서 ⚠ 줄로 로그와 텔레그램 본문에 싣는다**
  (거부 본문과 PRE-GENESIS 본문 포함). 침묵은 잎 밖에 쓴 무언가를 숨긴다.
- **잎마다 자기 보관소와 자기 설정.** 세대 번호가 `backup_root` 단위라
  (`backup_set.py::next_generation` · `cold_backup.py::_highest_cold_generation`), 잎 둘이 한
  루트를 쓰면 같은 밤에 같은 세대 번호를 받아 둘째가 산출물 충돌로 거부된다. 그래서 잎마다
  `<콜드 루트>/<잎>/{backups,archives,verify}` 를 쓰고, `<콜드 루트>` 는 스크립트에 적지 않고
  **기준 설정의 세 경로가 공유하는 부모**를 읽는다(셋이 한 부모를 공유하지 않거나 `/` 바로
  밑이면 거부). 잎의 설정은 `$COLD_CONFIG_DIR/leaves/<잎>/evidence_cold_backup.yaml` 이고
  **기준 설정에서 실행마다 다시 만든다**(temp → `mv`, 600) — 만든 뒤 (a) 세 경로 줄이 각각
  기대값 하나인가 · (b) 잎 경로를 담은 줄이 정확히 셋인가 · (c) 그 셋을 뺀 나머지가 기준
  설정과 바이트 단위로 같은가를 **따로** 묻고 하나라도 틀리면 그 잎을 돌리지 않고 거부한다.
  잎 보관소 셋은 미리 만든다 — 로더가 요구해서가 아니라, 보관소를 못 만드는 호스트에서
  잎 이름을 든 **래퍼 거부**가 CLI 의 중간 실패보다 먼저 나게 하려는 것이다. (이 문단의 1차 판은
  이유를 「모드 — python 의 mkdir 은 cron 의 umask 로 755 를 만든다」라고 적었다. 모드 사유는 아래
  전역 umask 로 옮겨 갔고, 그 숫자도 실측으로는 755 가 아니라 **775** 였다.)
  ⚠ **모드는 2026-10-06 부터 래퍼 맨 위의 `umask 077` 한 줄이 지킨다 — 단 하나, verify 스크래치는
  예외다(아래)**(A3-F3). 10-04 판은 잎 루트만 `umask 077` 로 미리 만들고 **CLI 가 쓰는 파일에는
  손대지 않아서**, 첫 실전 실행(10-06 18:00)의 산출물이 cron 의 umask 를 물려받았다 —
  아카이브·리포트·매니페스트 **664**, 세대 디렉터리 `backups/gen1/` **775**, 그 안의 비압축 sqlite
  사본 넷 **644**(실측 `cold-a3/mode-fix-20261006.txt` 「before」). 아카이브와 비압축 세대에는 계좌
  좌표가 든 증거 DB 가 그대로 들어 있으므로 `tos-paper-boot-history.md` §7.2 좌표 규율의 600/700 이어야
  한다. 그래서 (1) 래퍼가 `set -u` 바로 뒤에 `umask 077` 을 두어 자식 CLI 까지 물려받게 했고,
  (2) gen1 산출물은 손으로 600/700 으로 돌렸다(같은 파일 「after-3」 전수 목록 — 파일 7 · 디렉터리 1).
  ⚠ **umask 가 닿지 않는 자리가 둘이다.** ① `backup_archive.py:331` 의 `extractall(verify_dir,
  filter="data")` — CPython 3.12 의 data 필터가 멤버마다 `mode & 0o755 | 0o600` 으로 **chmod** 한다
  (코드에 `chmod`/리터럴 모드는 0건이지만 이 필터가 모드를 쓴다). 멤버가 600 인 아카이브(gen2 부터)는
  600 으로 풀리지만, **gen1 은 멤버가 tar 안에 644/664 로 기록돼 있어**(`tar -tvJf` 실측 — 손으로
  고친 것은 아카이브 **파일**이고 안의 멤버 모드는 그대로다) 재검사 때 verify 스크래치에 644 사본이
  생긴다. 디렉터리가 700 이라 밖에서 보이지 않고 §7 재검사는 끝에 verify 디렉터리를 지우지만, gen1
  을 복원할 때는 **`umask 077` 아래에서** 풀어 비root tar 가 umask 를 적용하게 한다(§7 ⚠).
  ② `cold-backup.cron.log` — cron 의 셸이 래퍼보다 먼저 연다(§4-5-1 행, 664 · 좌표 없음).
  잎 루트의 `( umask 077 && mkdir … )` 는 전역과 중복이지만 **일부러 남겼다**(전역 줄이 옮겨지거나
  지워져도 보관소만은 조여진 채 남게). ⚠ 설치본의 주석 둘은 낡았고 sha 를 바꾸지 않으려 그대로
  두었다: 445행 「`umask 077` 로 만드는 이유는 … 모드 때문이다(헤더 참조)」는 헤더가 이제 부정하는
  사유이고, 헤더 119–124행의 census 「파일 14 · 디렉터리 11」은 빌드 중간 측정이라 인용할 아티팩트가
  없다(인용할 수 있는 census 는 아래 27/19 · 43/22). 다음 래퍼 변경 때 함께 고친다.
  ⚠ 여기서부터 래퍼가 **쓴다**:
  그 뒤의 거부 본문은 「아무것도 쓰이지 않았다」 대신 **무엇을 이미 썼는지**(잎별 설정
  디렉터리 · 보관소 · 파생 설정 몇 개)를 말한다 — 가드가 자기가 막는다고 말한 것을 허용하는
  모양을 피하려는 것이다.
- **열린 핸들 검사**를 잎마다 돌린다(`fuser "$DATA_DIR/$leaf"/*.sqlite3`). **잎이 하나라도**
  열려 있으면 실행 전체를 `refused` 한다 — 열린 잎만 건너뛰면 그 밤의 메시지는 나머지 잎의
  OK 로 초록처럼 보이고 멎지 않은 런타임이라는 사실이 사라진다. ⚠ 한쪽 방향만 말하는
  검사이고(§4-5-2), `fuser` 가 없는 호스트에서는 **검사를 돌리지 못했다고 로그에 적고
  지나간다** — 못 돌린 검사를 통과로 적지 않는다.
- **잎마다 한 번씩** `cold-backup --data-dir <부모>/<잎> --config-dir <기준>/leaves/<잎>
  --custody-root <커스터디>` 를 돌린다(커스터디는 읽기만 하므로 가르지 않는다). **첫 실패
  잎에서 멈추지 않는다** — 잎 하나가 거부됐다고 뒤를 안 돌리면 다음날 아침에 답이 필요한
  질문(「다른 잎은 백업됐나」)에 아무도 답하지 못한다. 잎마다 기존 규칙으로 분류하고
  (`classify()` 불변 — §4-5-1), **텔레그램은 한 통**이다: 머리줄이
  `잎 N개: OK · REFUSED · FAILED · UNCLASSIFIED` 수를 말하고 그 아래 **잎마다 한 줄**
  (`<잎> OK — …` / `<잎> REFUSED — <cold-backup: 줄>`), 일어난 결말의 조치 문단, ⚠ 잎 밖
  항목 줄, 경로 꼬리. 네 수의 합은 잎 수와 같아야 한다. **종료코드는 가장 나쁜 잎**이다 —
  전부 verdict 여야 0, 하나라도 아니면 1. 1 은 「아무것도 안 됐다」가 아니라 「전부 되지는
  않았다」다. 임시 파일 한 쌍을 잎마다 `>` 로 비워 돌려 쓰므로 앞 잎의 출력이 뒤 잎의 분류로
  새지 않고, 텔레그램으로 나가는 CLI 출력은 `cold-backup: ` 로 시작하는 한 줄뿐이다.
- **대상이 아직 없는 창**: 부모가 없거나 **잎이 0개**이고 오늘이 `COLD_TARGET_BORN_ON`(기본
  `2026-10-06`) **전**이면 `PRE-GENESIS`, 종료코드 0(어느 쪽 부재인지 본문이 말한다).
  `BORN_ON` **당일부터** 같은 부재는 `refused`, 종료코드 1 이다. 날짜 경계를 둔 이유:
  「없으면 조용히 0」을 날짜 없이 두면 genesis 이후 잎이 **사라진** 날에도 영원히
  초록으로 끝나 백업이 멈춘 것을 아무도 모른다.
  ⚠ **`COLD_TARGET_BORN_ON` 은 `YYYY-MM-DD` 여야 하고, 아니면 거부된다.** 형식(정규식)과
  달력 유효성(`date -d` 왕복)을 **둘 다** 본다 — `date -d` 혼자서는 `2026/10/06` 를 받아
  정규화해 버리고, 정규식 혼자서는 `2026-02-30` 을 통과시킨다. 검증이 없던 판에서는
  `2026/10/06` · `6-10-2026` · `TBD` 가 모두 오늘보다 「커서」 래퍼를 PRE-GENESIS
  종료코드 0 에 **영구히** 묶었다.
  대상 자리에 **일반 파일**이 있으면(`[ ! -d ]` 는 그것도 참이다) 「아직 없다」가 아니라
  오타이므로 날짜와 무관하게 `refused` 다.
  ⚠ **검증이 막는 것은 「날짜가 아닌 값」이지 「먼 날짜」가 아니다.** `9999-12-31` 은 형식도
  달력도 통과하므로 PRE-GENESIS 를 영원히 돌려준다. 그래도 코드로 상한을 두지 않았다 —
  기본값은 파일에 박혀 있고(`2026-10-06`) 그 값을 넘기는 것은 **운영자가 환경변수로
  직접 적을 때뿐**이라, 임의의 상한을 두면 막는 것 없이 정당한 일정 변경만 거부한다.
  바꾼 날짜가 맞는지는 §4-5-6 의 아침 확인이 본다.
- 인자는 `--selftest` 하나만 받는다. 그 밖의 인자는 **종료코드 2 로 멈춘다** — 오타 하나가
  진짜 백업을 일으키지 않게.
- **`.env` 에서 `TELEGRAM_BRIEFING_*` 두 줄만** 읽는다(전체 소싱도, 토큰 로깅도 없다).
  보낼 본문은 **보내든 안 보내든** 로그에 한 번 적힌다.
- **자기 자신을 지우지 않고 crontab 에도 손대지 않는다.** 반복 일정이라 disarm 이 없다.
- `COLD_NOTIFY=0` 은 **손으로 돌려 보는 dry 실행 전용**이다. cron 줄은 설정하지 않는다.
  `COLD_LOCK`(flock 파일 경로)도 같은 부류다 — 기본 락을 열 수 없는 자리에서 스크래치 좌표
  (`COLD_DATA_DIR`·`COLD_CONFIG_DIR` 도 함께 바꾼)로 돌려 볼 때만 쓴다. 진짜 좌표에서 락을
  바꾸면 야간 실행과 겹쳐 같은 잎에서 같은 세대 번호를 받는다.

결말과 통지 — **일곱 가지이고, 통지가 가는 쪽과 안 가는 쪽을 섞지 않는다.** 잎 순회 판부터
`verdict`/`refused`/`failed`/`unclassified` 는 **잎 단위**의 분류이고 텔레그램 한 통의 머리줄이
네 수를 센다(위 「잎마다 한 번씩」). 종료코드는 가장 나쁜 잎의 것이다:

| 결말 | 종료코드 | 조건 | 텔레그램 | 줄이 말하는 것 |
|---|---|---|---|---|
| `verdict` | 0 | **모든 잎**에서 CLI 가 0 | **보냄** | 잎마다 아카이브가 존재·되읽힘·전 멤버 digest 일치·체인 재검증. 바닥 경고가 붙어도 **그 잎의 백업은 검증됐다**(경고는 그 잎의 OK 줄에 매달린다). 2026-12-23 부터는 **또는** 그 잎이 마지막 검증 세대와 바이트 단위로 같아 새 세대를 뜨지 않았다 — 그 잎의 줄은 `<잎> OK — cold-backup: unchanged since gen{N} …` 이다(§0). 래퍼는 바뀌지 않았다(종료코드 0 을 verdict 로 세고 CLI 의 stdout 한 줄을 그대로 싣는다) — 설치본 머리말의 verdict 설명은 앞의 뜻만 적고 있다 |
| `PRE-GENESIS` | 0 | 부모 부재 또는 잎 0개 · `BORN_ON` 전 | **보냄** | 백업할 것이 없다. 결함이 아니라 일정 |
| `SKIP` | 0 | 락을 다른 실행이 보유 | **보냄** | **이 밤의 백업은 돌지 않았다.** 앞 실행이 매달렸는지 본다 |
| `refused` | 1 | `cold-backup: [<layer>\|<조치>\|<대상> ]refused — …` 또는 래퍼 자신의 거부 | **보냄** | 규칙이 아니라고 했다. 접두 단어로 §5 를 찾는다. ⚠ **「아무것도 쓰지 않았다」는 착수 전 거부에만 해당한다** — 아카이브 단계의 넷(`archive`·`integrity`·`migrate`·`schema`)은 비압축 세대·매니페스트·`gen{N}.verify` 를 남긴다(§5 머리말). `custody refused` 는 **양쪽에 다 있다**: 프리플라이트에서 나오면 아무것도 안 남고, 체인 연속성(`KeyContinuityRefused`)에서 나오면 남는다 — §5 머리말이 가른다. ⛔ 「내일 다시」라고 적지 않는다 — 재실행이 답이 **아닌** 것이 셋이다: `integrity refused` · `migrate refused` · `schema refused`. 그 셋에서는 밤마다 세대가 하나씩 는다 |
| `failed` | 1 | `cold-backup: <stage> failed — …` | **보냄** | 실행은 적법했고 환경이 무너졌다. 호스트를 고친 뒤 다시 돈다(다음 세대로 간다) |
| `unclassified` | 1 | 위 어느 형태도 아닌 줄 | **보냄** | 래퍼가 모르는 형태다. 못 알아본 줄을 깨끗한 분류로 접어 넣지 않는다 |
| `ABORT` | **2** | 로그 디렉터리 생성 실패 · 락 파일 열기 실패 · 모르는 인자 · 인자 과다 · mktemp 실패 | ⛔ **못 보냄** | 통지 수단 자체를 세우지 못한 경우다. 앞의 넷은 **stderr 한 줄**뿐이고(로그 파일에도 안 남는다), mktemp 실패만 `log()` 를 거쳐 **래퍼 로그와 stdout 양쪽에** 남는다. 어느 쪽이든 cron 리다이렉트가 받는 곳은 `cold-backup.cron.log` 다 — **§4-5-6 의 아침 확인이 이것을 잡는 유일한 수단이다** |

통지가 **빠질 수 있는** 두 경우도 적어 둔다: `.env` 의 briefing 두 줄이 없으면 실행은
계속되고 로그에 `notify skipped: briefing credentials not found` 가 남는다. curl 이
실패하면 `telegram notify FAILED` 가 남고 종료코드는 바뀌지 않는다. **둘 다 텔레그램에는
아무것도 가지 않는다** — 그래서 아침 확인이 통지의 대체가 아니라 **짝**이다.

### 4-5-6. 다음날 아침 확인 (통지의 대체가 아니라 짝)

텔레그램이 조용한 데에는 두 가지 이유가 있다 — **잘 돌았다**와 **통지 자체가 못 갔다**
(종료코드 2 의 ABORT · briefing 자격증명 부재 · curl 실패 · cron 이 아예 안 뜸).
둘을 가르는 것은 아침의 세 명령이다.

```bash
# 1) 어젯밤 마지막 블록이 모든 잎에서 verdict 로 끝났는가
tail -n 60 ~/.local/state/tos/cold-backup.log
#    잎마다 `=== cold-backup [A05610] rc=0 class=verdict` 한 줄, 끝에
#    `=== cold-backup wrapper 끝 rc=0 (잎 N개 중 verdict N)` — 두 N 이 같아야 한다.
#    ⛔ 로그에 `SKIP —` 가 보이면 **백업은 돌지 않았다** — 종료코드 0 이어도 그렇다.
#    `PRE-GENESIS` 도 마찬가지다(그 잎의 COLD_TARGET_BORN_ON 전에는 정상).
#    ⚠ `WARNING — ⚠ … 계약월 잎이 아닌 항목` 줄이 있으면 부모 밑에 잎 밖의 무언가가 있다.

# 2) 그날 쓰인 잎마다 세대가 하나씩 늘었는가
ls -l ~/.local/state/tos/paper-cold/*/archives/
#    그날 스토어가 바뀐 잎마다 gen{N}.set.tar.xz + gen{N}.cold-backup.report.json 한 쌍.
#    바뀌지 않은 잎(닫힌 계약월 · 세션이 없던 날)은 로그의 그 잎 줄이 `unchanged since gen{N}`
#    이고 세대가 늘지 않는다(§0). ⚠ 살아 있는 잎이 거래일에 `unchanged` 로 끝났으면 그날 그
#    잎에 아무것도 쓰이지 않은 것이다 — 세션이 돌았는지 본다.
#    번호가 건너뛰어 있으면 그 밤에 그 잎의 스냅숏이 중도 사망한 것이다(§5 — 지우지 말 것).
#    세대 번호는 **잎마다 따로** 센다 — 두 잎의 gen3 은 같은 밤이 아닐 수 있다.
#    ⛔ 콜드 루트 바로 밑의 `archives/`(잎 없는 옛 경로)는 비어 있어야 한다.
#    ⚠ 여기(아카이브 쪽)의 세대는 **지워지지 않는다**. `keep_uncompressed_generations` 를
#    켰다면 줄어드는 것은 `backups/gen{N}/`(비압축) 쪽뿐이고, 그 밤에 무엇을 지웠는지는
#    로그의 그 잎 verdict 줄 끝에 `; pruned uncompressed gen3, gen4` 로 붙는다(§0).

# 3) 잎마다 마지막 보고서가 실제로 검증됐고 바닥 위인가
for leaf in ~/.local/state/tos/paper-cold/A0[0-9][0-9][0-9][0-9]/; do   # 래퍼와 같은 길이 고정 글로브
  echo "== $leaf"
  jq '{generation, archive_bytes, chain_verified, files_verified,
       minimum_free_bytes, free_bytes_below_minimum_after}' \
    "$(ls -t "$leaf"archives/*.cold-backup.report.json | head -1)"
done
#    chain_verified=true · free_bytes_below_minimum_after=false 여야 한다.
#    후자가 true 면 **다음 실행이 거부된다** — 조치는 §6(저장공간). 바닥은 장치 단위라
#    (§4-5-1 ⚠ 단일 장치) 한 잎에서 울리면 전부에서 울린다.
```

로그가 **어제 날짜에서 멈춰 있고 아무 블록도 없으면** cron 이 뜨지 않은 것이다. 그때는
`~/.local/state/tos/cold-backup.cron.log` 와 `crontab -l` 을 본다 — cron 로그에는 **매 실행의
래퍼 줄이 그대로 쌓이므로**(§4-5-1), 거기에도 어제 날짜가 없으면 cron 이 안 뜬 것이고, 거기에만
있고 래퍼 로그에 없으면 rc 2 ABORT(로그 디렉터리·락·인자)다.

## 5. 거부되거나 실패하면 무엇을 하는가

**두 가지를 구분해 적는다.** `refused` = **규칙이 아니라고 했다**. `failed` = 실행은
적법했는데 **환경이 무너졌다**(런타임이 아직 핸들을 들고 있다 · 디스크가 찼다 · 커스터디를
못 읽는다 · 매니페스트가 안 열린다). 다음 조치가 다르기 때문에 한 단어로 뭉개지 않는다.
어느 쪽이든 **종료코드 1 · stderr 한 줄 · traceback 없음**이다.

⚠ **「refused = 아무것도 쓰지 않았다」는 절반만 참이다.** 착수 전 거부(설정 · 경로 · 용량
바닥 · 산출물 충돌)는 정말로 아무것도 쓰지 않는다. 그러나 **아카이브 단계에서
나오는 거부**(`archive refused` · `integrity refused` · `migrate refused` ·
`schema refused`)는 스냅숏이 **이미 끝난 뒤**다 — 비압축 `gen{N}/` 과 매니페스트가 완전한
채로 남는다. 없는 것은 `.tar.xz` 와 보고서다.

⚠⚠ **`custody refused` 는 어느 쪽인지 접두만으로 갈리지 않는다 — 발생지가 둘이다**
(리뷰 #855 2회차 노트 a).

- **프리플라이트 커스터디 — 아무것도 쓰지 않는다.** 스냅숏 **앞**에서 커스터디를 한 번
  읽어 본다(`cold_backup.py` 의 `_stage("custody", key_provider.current)`). 커스터디 루트가
  없거나 못 읽히면 `CustodyError`/`CustodyLoadRefused` 가 여기서 나오고, 그때는 세대
  디렉터리도 매니페스트도 생기지 않았다.
- **아카이브 단계의 체인 연속성 — 산출물이 남는다.** `KeyContinuityRefused` 는
  `SqliteEvidenceStore` 를 **열 때** 나오고, `verify_archive` 가 압축을 풀어 놓은 사본
  위에서 바로 그 스토어를 연다. 그 거부는 위 넷과 같은 자리에서 나오므로 비압축 세대 ·
  매니페스트 · `gen{N}.verify` 가 **남는다**.

접두를 둘로 쪼개지 않는 이유: 운영자의 다음 조치는 양쪽 다 **커스터디를 고치는 것**이고,
남은 산출물을 어떻게 할지는 아래 문단이 접두와 무관하게 말한다. 갈라야 하는 것은 조치가
아니라 **서술**이다.

검증 스크래치 `verify_root/gen{N}.verify` 는 **압축 해제가 시작된 뒤의 거부에만** 남는다
(성공했을 때만 지우므로): `integrity`·`migrate`·`schema` refused 는 셋 다 해제본 위에서
저장소를 열다가 나오므로 항상 남고, `archive refused` 는 **경우가 갈린다** — xz 스트림
자체가 깨진 경우는 해제 전에 끊기므로 아무것도 만들지 않는다(그 거부 문구가 경로를
말하지 않는 것이 그 표시다).

⚠ **그래서 거부가 반복되면 디스크가 는다.** 다음 실행은 **다음 세대 번호**를 쓰므로,
무인 레인을 거부하는 대상에 걸어 두면 **밤마다 비압축 사본이 하나씩 쌓인다**. 사람이
조치할 때까지 멈추지 않는다 — 특히 재실행이 답이 아닌 셋(`integrity` · `migrate` ·
`schema` refused)에서는 「내일 다시」가 곧 「매일 한 세대씩」이다. §6 의 용량 바닥이
언젠가 그것을 멈추지만, 그때는 백업이 **아예** 안 돌게 된다.

| stderr 접두 | 뜻 | 조치 |
|---|---|---|
| `cold-backup: refused — … does not exist` | 설정 파일이 없다 | §2 로 만든다. `--config-dir` 가 **디렉터리**인지 확인(파일 경로가 아니다) |
| `… is still null (named-TBD)` | 설정이 안 채워졌다 | 호스트 좌표 셋 + 용량 바닥을 채운다. 저장소의 paper 사본은 원래 null 이다 |
| `… starts with '~' … no tilde expansion` | `~` 로 시작하는 경로를 적었다 | 실제 절대경로로 바꾼다. 이 로더는 `~` 를 전개하지 않는다 |
| `… is not an absolute path` | 상대경로를 적었다 | 절대경로로 바꾼다 |
| `… is inside the live data directory` / `CONTAINS the live data directory` / `is inside the git worktree` | 보관 경로가 있어서는 안 되는 자리다 | §2 의 경로 규칙대로 옮긴다 |
| `… below the configured floor` | 용량 바닥 미만 — **아무것도 쓰지 않았다** | §6 |
| `cold-backup: snapshot refused — …` | durable set 자체 문제(파일 부재 · 세대 역행) | `backup_root` 가 맞는 트리인지, `evidence`/`rcl`/`inbox` 가 있는지 확인 |
| `… is inside <other root>` / `are the same directory` | 세 트리가 겹친다 | §2 — 셋은 일부러 떼어 둔다 |
| `… exists and is not a directory` | 보관 경로 자리에 **파일**이 있다(오타) | 경로를 고친다. 스냅숏 전에 잡힌다 |
| `… the archive/report/verify scratch for generation N already exists` | 그 세대의 산출물이 이미 있다 | 보통은 일어나지 않는다(할당기가 콜드 보관소도 센다). 일어났다면 그 파일을 옮기거나 지우지 말고 **왜 있는지** 먼저 본다 |
| `cold-backup: archive refused — …` | 압축본이 되읽히지 않았다 **또는 검증 디렉터리가 이미 있다** | 아래 |
| `cold-backup: integrity refused — …` | ⛔ **아카이브의 증거 체인이 재검증되지 않았다** | **재실행이 답이 아니다** — 아래 「압축본을 신뢰하지 않는다」 |
| `cold-backup: custody refused — …` | 커스터디 키를 읽을 수 없거나 세대가 이어지지 않는다 | 경로·소유자·0600 모드·`evidence.key.<generation>` 존재 확인(§1). **스냅숏 전에** 잡힌다 |
| `cold-backup: migrate refused — … is BEHIND …` | ⛔ **대상이 이 코드보다 옛 스키마다** | **재실행이 답이 아니다** — 재실행은 on-disk `PRAGMA user_version` 을 바꾸지 못한다. `docs/runbooks/tos-paper-boot-history.md` §4-A 의 `migrate` 를 **그 `--data-dir` 에** 돌린 뒤 다시 돈다. 이 방향은 **메시지가 조치를 그대로 말한다**. 비압축 스냅숏·매니페스트·`gen{N}.verify` 는 **남고**, 거부가 반복되면 밤마다 한 세대씩 쌓인다(위 ⚠) |
| `cold-backup: schema refused — … is AHEAD …` | ⛔ **대상이 이 코드보다 새 스키마다** — 그 파일을 쓴 쪽이 더 새 코드다 | **`migrate` 는 답이 아니다 — 그쪽도 거부한다**(`operations/schema_migrations.py` 의 AHEAD 가드가 아무것도 쓰기 전에 끊는다). 둘 중 하나다: (a) 그 저장소를 쓴 **코드 버전으로 되돌려** 돌린다, (b) 이 레인을 **멈춘다**(cron 줄을 빼는 것은 운영자). ⚠ 이 방향은 **메시지가 조치를 말하지 않는다** — 접두가 BEHIND 와 갈라져 있는 이유가 그것이다. 산출물은 위 행과 같다 |
| `cold-backup: snapshot failed — OperationalError: database is locked` | **런타임이 아직 떠 있다** — §1 전제 1 위반 | 런타임을 멈추고 다시 돌린다. cron 시각을 당겼는지 본다 |
| `cold-backup: snapshot failed — OSError: … No space left …` | 복사 도중 디스크가 찼다 | §6. 남은 `gen{N}/` 는 **지우지 않는다** — 다음 실행은 그 번호를 건너뛴다 |
| `cold-backup: prune failed — …` | 비압축 세대를 지우다 환경이 무너졌다(권한 · I/O). **아카이브 · 검증 · 보고서는 이미 끝난 뒤**다 — 새 세대를 떴다면 그 세대는 보고서까지 온전하고, 건너뛴 경로였다면 애초에 아무것도 새로 쓰지 않았다. 후보는 **세대 번호 순으로 모두 시도한 뒤** 오류 하나로 보고된다 — 그 메시지가 **지운 세대와 못 지운 세대를 그 예외와 함께** 적는다(#1455). 지워진 것은 지워진 채로 남는다 | 권한·마운트를 고친다. 메시지의 「could not delete」 쪽만 보면 된다. 다음 밤은 **set 이 그대로면** 새 세대를 뜨지 않고 정리만 다시 시도하고(그 세대의 보고서가 있어 skip 판정이 선다), **아직 도는 잎이면 그 밤의 새 세대를 뜬 뒤** 같은 후보를 다시 시도한다 — 「새 세대를 뜨지 않는다」는 멈춘 잎 이야기다. ⚠ 고칠 때까지 **밤마다 종료코드 1 과 통지**가 간다 — 정리가 막힌 채로 초록이 되지는 않는다. 보고서를 정리보다 먼저 쓰는 이유가 이것이다(#1453): 그 전에는 실패한 밤마다 보고서 없는 세대가 하나씩 쌓이고 그것들은 영영 보증을 통과하지 못했다 |
| `cold-backup: report failed — …` (**첫 쓰기** — 그 세대의 보고서가 **없다**) | 보고서를 쓰다 환경이 무너졌다(디스크 · 권한). **아카이브와 검증은 끝난 뒤**다 — 비압축 `gen{N}/` · 매니페스트 · `.tar.xz` 는 온전하고, 없는 것은 보고서뿐이다. 삭제는 보고서 **뒤**에 돌므로 이 밤에는 아무것도 지워지지 않았다 | 디스크·권한을 고친다. ⚠ 이 세대는 **보증(§0)을 통과하지 못한다** — 보고서가 없으니 다음 밤은 set 이 그대로여도 **새 세대를 뜨고**(건너뜀 판정의 ①), 그 비압축 트리는 이후 어느 실행에서도 **정리되지 않는다**. 재실행이 그 세대의 보고서를 만들어 주지도 않는다(다음 번호로 간다). 그 트리를 어떻게 할지는 **사람이 정한다**: §7 의 `verify_archive` 로 그 세대의 아카이브가 실제로 풀리는지 먼저 확인하고, 그 뒤 무엇을 남기고 무엇을 치울지는 운영자 결정이다(이 도구는 보고서 없는 세대를 지우는 절차를 제공하지 않는다) |
| `cold-backup: report failed — …` (**다시 쓰기** — 정리 뒤) | 같은 단계 이름이지만 자리가 다르다. 정리 손잡이를 켜면 보고서는 정리 **앞뒤로 두 번** 쓰인다(뒤쪽은 `pruned_generations` 와 회수된 여유를 적는 다시 쓰기다) — 그래서 이 실패는 **삭제 뒤**다 | 디스크·권한을 고친다. 두 쓰기 모두 같은 디렉터리의 `.partial` 에 쓰고 바꿔 끼우므로, **먼저 쓴 보고서는 멀쩡히 남는다**(#1455) — 그 세대는 보증을 통과하고 다음 밤은 (set 이 그대로면) 정리만 다시 시도한다. 그 보고서에는 그 밤 지운 세대가 **안 적혀 있다**(지워진 것은 지워진 채다 — 무엇이 지워졌는지는 `backup_root` 를 본다). `.partial` 은 성공·실패 어느 쪽으로도 **남지 않는다**(실패하면 지운다 · #1457 N4). 그래도 보인다면 프로세스가 통째로 죽은 자리다: 다음 실행을 막지 않지만, 지우기 전에 **왜 있는지** 본다 |
| `cold-backup: archive failed — …` | 압축·검증 단계에서 환경이 무너졌다 | 비압축 스냅숏은 남아 있다. 원인을 고치고 다시 돌린다(다음 세대로 간다). ⚠ 2026-10-03 **이전에는** `SchemaVersionRefused` 도 이 접두로 나왔다 — 그것은 환경 고장이 아니라 판정이고, 지금은 위의 `migrate refused`/`schema refused` 두 행이다(§4-5-2 의 ⚠ 문단) |
| `cold-backup: failed — <ExcType>: …` | 단계 이름이 없는 형태 — 디스패치가 분류표의 어느 접두에도 못 넣은 예외다 | 위 행들과 같은 「환경」 취급이되, **예외 타입을 그대로 보고한다**. 분류표에 빠진 판정일 수 있다 |
| `cold-backup: config failed — …` | 설정 로더가 이 모듈이 모르는 방식으로 깨졌다 | 메시지의 예외 타입을 그대로 보고한다 — 결함일 수 있다 |

`archive refused` 일 때:

- **비압축 스냅숏은 그대로 남는다.** 그 세대의 백업은 완전하다 — 잃은 것은 압축본뿐이다.
- `verify_dir … already exists` 면 이전 실행이 남긴 `verify_root/gen{N}.verify` 를 확인하고
  (그 안의 압축 해제 사본이 **실패 원인의 증거**다) 치운 뒤 다시 돌린다. 이미 있는
  디렉터리로 읽어 들이기를 거부하는 이유는, 빠진 멤버를 오래된 파일이 가려 검증을 통과시킬
  수 있기 때문이다.
- digest 불일치(`archive refused`)·체인 실패(`integrity refused`)면 그 세대의 **압축본을
  신뢰하지 않는다**. 비압축 사본으로 `restore-drill` 을 돌려 원본 쪽이 멀쩡한지 먼저 가린다.
  **`integrity refused` 는 특히 재실행으로 지나가지 말 것** — 라이브 체인 자체가 의심된다는
  뜻일 수 있다.
- **재실행이 답이 아닌 접두는 셋이다**: `integrity refused`(압축본을 신뢰하지 않는다) ·
  `migrate refused`(대상이 구 스키마 — `migrate` 를 먼저 돌린다) · `schema refused`(대상이
  **이 코드보다 새 스키마**(AHEAD) — `migrate` 는 **이쪽도 거부한다**. 조치는 그 파일을 쓴
  **코드 판으로 올리거나** 이 레인을 멈추는 것이고, 둘 중 무엇인지는 이 명령이 고를 수
  없다). 나머지는 원인을 고치고 다음 밤으로 넘긴다. ⚠ 이 문장은 `schema refused` 가 생긴
  뒤에도 「둘」로 남아 있었다 — §4-5-4 의 거동표는 셋으로 고쳐졌는데 여기가 따라오지
  않았다(리뷰 #855 2회차 지적 4).
- 같은 세대의 `.tar.xz` 가 이미 있으면 덮어쓰지 않고 거부한다. 재시도는 그 파일을 치우거나
  다음 세대로 간다.

**반쯤 쓰다 만 `gen{N}/` 를 발견했을 때** (스냅숏이 죽은 자리):

- **지우지 않는다.** 다음 실행은 그 번호를 **건너뛴다** — 세대 할당이 매니페스트뿐 아니라
  디렉터리도 센다. 한 번의 일시적 고장이 매일 밤 반복되는 거부로 굳는 일은 없다.
  `keep_uncompressed_generations` 를 켜도 **이것은 지워지지 않는다**: 매니페스트가 없으니
  §0 의 보증이 성립하지 않고, 보증 없는 세대는 남기는 쪽이다. 치우는 것은 사람이다.
- 손으로 같은 번호를 다시 쓰려 하면(`backup-set --generation N`) 이름 붙은 거부가 나온다:
  `backup_set: … already exists … died part-way`. 내용을 확인한 뒤 **dest_dir 밖으로**
  옮기거나 그대로 둔다.

## 6. 용량 경보가 울리면

- **실행 전** 여유가 바닥 미만이면 아무것도 쓰지 않고 거부한다.
- 실행 **도중** 바닥을 지났으면 그 백업은 **끝까지 가고 검증까지 통과한 뒤** stderr 로
  `WARNING` 을 찍고 종료코드 0 으로 끝난다. 검증된 백업을 경보 때문에 되돌리지 않는다.
  보고서의 `free_bytes_below_minimum_after` 가 `true` 로 남고, **다음 실행이 거부된다.**
- **조치는 저장공간이다** — 디스크를 늘리거나, 오래된 아카이브를 **다른 매체로 옮긴다.**
  이 도구는 아카이브(`.tar.xz`) · 보고서 · 매니페스트를 지우지 않고, 지우는 절차도 제공하지
  않는다. 검증된 증거 사본의 파기는 ADR-002-016 §17 의 대상(승인된 정책 · 실효적 이중 통제 ·
  범위 증명 · 만료된 보류 · 무결성 보존 툼스톤)이고, 계획 §4 트랙 B 가 열릴 때 다룬다.
- **비압축 `gen{N}/` 는 다르다.** `keep_uncompressed_generations`(§2)를 켜면 검증된 아카이브가
  보증하는 묵은 비압축 세대는 밤마다 정리된다(§0). ⚠ **그 정리는 용량 바닥보다 늦게 돈다** —
  이미 바닥 미만이면 실행이 **먼저 거부되고 정리는 돌지 않는다**(거부 문구가 그렇게 말한다).
  그 상태를 푸는 것은 여전히 사람이다: §0 의 보증 조건(매니페스트 · 아카이브 · 크기가 맞는
  보고서)을 확인한 뒤 묵은 `backup_root/gen{M}/` 를 손으로 치우거나, 저장공간을 늘린다.
  그 다음 밤부터 이 손잡이가 같은 일을 자동으로 한다.

## 7. 보관본 재검사 (새 압축 없이)

몇 달 묵은 콜드 사본이 아직 읽히는지 확인할 때는 새 백업을 만들지 않고 공개
`verify_archive` 를 쓴다:

⚠ **아래 스니펫의 경로는 예시다.** 기준 설정(§4-5-1)의 `backup_root` · `archive_dir` ·
`verify_root` 와 그 잎 이름으로 바꿔 읽는다.
⚠ **재검사도 복원도 `umask 077` 아래에서 돌린다.** `verify_archive` 의 data 필터는 멤버 모드를
`& 0o755 | 0o600` 으로 쓰고, 비root `tar` 는 umask 를 적용한다. 첫 잎의 gen1 은 `umask 077`
판 이전에 떠서 멤버가 644/664 로 기록돼 있으므로, 느슨한 umask 로 풀면 증거 DB 사본이 644 로
생긴다. 그 뒤 세대는 멤버가 600 이라 어느 쪽으로 풀어도 600 이다.
⚠ **`expected_owner_uid` 는 생략할 수 없다**(키워드 전용 필수 인자 — 빼면 `TypeError` 로
멎는다. 2026-12-24 에 그 인자 없는 옛 스니펫 그대로 돌려 6/6 이 그랬다 · #1455). CLI 도 같은
값을 준다(`compose/_backup_dispatch.py` 의
`FileKeyProvider(args.custody_root, expected_owner_uid=os.getuid())`). 그 검사는 **키 파일의
소유자와 지금 돌리는 프로세스가 같은 사용자**일 것을 요구하므로(`0600` 모드와 함께 · 설계
#40 D4.1), 다른 uid 를 적어 맞출 수 없다 — 그 커스터디 루트의 소유자로 돌린다.

```python
import os
from pathlib import Path
from tos_runtime.custody.key_provider import FileKeyProvider
from tos_runtime.operations.backup_archive import verify_archive

verify_archive(
    Path("/home/deploy/.local/state/tos/paper-cold/gen1.set.tar.xz"),
    Path("/home/deploy/.local/state/tos/paper-backups/gen1.set.manifest.json"),
    Path("/home/deploy/.local/state/tos/paper-verify/gen1.recheck"),  # 없는 경로여야 한다
    key_provider=FileKeyProvider(
        Path("/home/deploy/.local/state/tos/paper-custody"),
        expected_owner_uid=os.getuid(),
    ),
)
```

통과하면 `ArchiveVerification` 을 돌려주고 검증 디렉터리를 지운다. 거부하면 그 디렉터리를
**남기고** 거부 메시지가 경로를 말한다. 검사는 셋이고 전부 fail-closed다: ① xz 스트림이
정확히 하나이고 끝까지 온전한가(무결성 검사 없는 컨테이너·뒤따르는 바이트·스트림 패딩 전부
거부) ② 멤버별 sha256 이 매니페스트와 같은가 ③ 증거 체인이 재검증되는가.

### 7-1. 정리된 세대를 복원할 때 — 아카이브를 먼저 푼다

`restore-drill`(과 `restore_set`)은 **매니페스트에 적힌 비압축 경로**(`files[*].path`)를
읽는다. 그래서 `backup_root/gen{M}/` 가 정리된 세대(§0)는 **바로 복원되지 않는다** — 매니페스트
와 아카이브는 남아 있어도 그 경로의 파일이 없다. 순서는 이렇다:

1. 위 `verify_archive` 로 그 세대를 **새 디렉터리**에 풀어 검증까지 통과시킨다(통과하면 그
   디렉터리를 지우므로, 복원이 목적이면 `tarfile`/`tar -xJf` 로 따로 한 번 더 푼다 —
   ⚠ `umask 077` 아래에서).
2. 푼 사본으로 작업한다. 매니페스트의 경로를 **고쳐 쓰지 않는다** — 매니페스트는 그 세대의
   digest 증거이고, 경로를 바꾸면 아카이브 안의 사본과 더 이상 바이트 단위로 같지 않아 그
   세대의 정리 보증(§0)이 깨진다.
3. `restore-drill`(과 `restore_set`)을 그 세대에 **그대로 돌리려면** 푼 스토어 파일을
   매니페스트가 적은 자리, 즉 `backup_root/gen{M}/` 에 **되돌려 놓는다** — 그 도구들은
   `files[*].path` 를 읽지, 푼 디렉터리를 보지 않는다.
   ⚠ 그때 아카이브의 **매니페스트 멤버(`gen{M}.set.manifest.json`)는 그 디렉터리에 넣지
   않는다.** 매니페스트의 자리는 `backup_root/` 바로 아래이고, 정리 보증은 트리 안의 항목이
   매니페스트가 적은 **파일 이름의 부분집합**일 것을 요구한다(§0) — 매니페스트 자신은 그
   목록에 없으므로, 트리에 같이 넣으면 그 세대는 **다시는 정리되지 않고** 밤마다 보증만
   통과하지 못한 채 남는다.
4. **작업이 끝나면 되돌린 `backup_root/gen{M}/` 을 직접 치운다.** 그대로 두면 남는다 —
   `restore_set` 이 되돌린 **그 트리의 스토어를 열기 때문에** 거기에 `-wal` · `-shm` 이
   생기고(실측: `evidence` · `rcl` · `inbox` 셋), 그 이름은 매니페스트에 없어 위의 부분집합
   조건에 걸린다. 그래서 그 다음 실행은 `pruned_generations` 가 비고 그 트리를 남긴다
   (임시 디렉터리 실측 · #1457 N2). 두 가지 중 하나를 한다: 그 트리를 통째로 지우거나,
   `-wal` · `-shm` 만 지운다(후자면 다음 실행이 그 세대를 다시 정리한다 — 같은 실측에서
   그 다음 실행의 `pruned_generations` 가 `(1,)` 로 돌아왔다). 그 곁파일은 복원이 **사본을 읽으며** 생긴 것이라
   지워도 잃는 행이 없고, 원본이 필요하면 아카이브를 다시 풀면 된다(§7 — 아카이브는 지우지
   않는다).

그래서 정리 손잡이를 켜기 전에 **아카이브가 실제로 풀리는지**(§7)를 한 번은 확인한다.
