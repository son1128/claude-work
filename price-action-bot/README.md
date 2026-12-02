# price-action-bot — 「3가지 질문」 프라이스 액션 자동매매 (P2: 백테스트)

유튜브 「서태준의 매매일지」의 *가격 움직임을 읽을 줄 알면, 매매는 믿을 수 없을 만큼 단순해집니다*
(2026-11-24)에서 말한 매매 기준을 **검증할 수 있는 코드**로 옮긴 프로젝트입니다.

- 질문 1 **방향**: 상위 시간봉의 고점·저점 순서 (HH/HL = 상승, LH/LL = 하락)
- 질문 2 **반응**: 추세 방향의 빈칸(FVG)에 닿은 *다음*, 사는(파는) 쪽이 이기는 캔들이 나오는가
- 질문 3 **어디서 틀렸나**: 진입 전에 손절가와, 시나리오 자체를 버리는 무효화 가격(CHoCH)을 따로 정함

> 이 시스템의 첫 번째 목적은 **돈을 버는 것이 아니라 영상의 주장을 검증하는 것**입니다.
> 영상의 "승률 30%"는 가정이고 금 예시는 가상 숫자였습니다. 진짜 질문은
> "비용을 빼고도 1:3에서 승률 25%를 넘는가"이고, 그 답이 나오기 전에는 실거래로 가지 않습니다.
> 투자 조언이 아닙니다.

## 단계 (현재: P1)

| 단계 | 내용 | 통과 기준 |
|---|---|---|
| P1 규칙 구현 | 규칙을 코드로, 단위 테스트, 차트로 눈 검수 | 사람이 고른 30개 사례에서 사람 판단과 90% 이상 일치 |
| **P2 백테스트** ← 지금 | 금 현물 1분봉 5년(2021~2025) + IBKR MGC로 재확인, 비용 포함 | 거래 200건 이상, 기대값 +0.1R 이상, 승률 ≥ 손익분기 + 3%p |
| P3 견고성 | 워크포워드, 파라미터 ±20%, 몬테카를로, 금·나스닥 교차 | 검증 구간 기대값이 플러스 유지 |
| P4 모의매매 | IBKR 모의계좌(TWS/Gateway 7497 포트) 6~8주 | 결과가 백테스트 분포 안에 있음 |
| P5 소액 실거래 | MGC 1계약, 위험 ¼ | — |

## 실행

Python 3.11+ 표준 라이브러리만 씁니다. 이 폴더 안에서:

```bash
python -m unittest discover -s tests -t .        # 테스트 (네트워크 불필요)

python -m pabot fetch binance --symbol PAXGUSDT --minutes 15 --days 1095   # -> data/PAXGUSDT_15m.csv
python -m pabot backtest data/PAXGUSDT_15m.csv --json                      # 요약 + data/backtest-*.json
python -m pabot review   data/PAXGUSDT_15m.csv                             # -> data/review-*.html (눈 검수)

# P2
python -m pabot fetch histdata --years 2021:2025 --months 2026-01:2026-11  # -> data/XAUUSD_15m.csv (약 1분)
python -m pabot p2 data/XAUUSD_15m.csv                                     # -> data/p2-XAUUSD_15m.md / .json

# IBKR MGC (TWS 또는 IB Gateway가 켜진 PC에서)
pip install -r requirements-ibkr.txt
python -m pabot fetch ibkr --port 7497 --months-back 24                    # -> data/MGC_15m.csv
python -m pabot p2 data/MGC_15m.csv

cp config.example.toml config.toml && python -m pabot -c config.toml backtest data/PAXGUSDT_15m.csv
```

### 보관 구간 잠금
`[general] holdout_from = "2026-01-01"` 이후 봉은 `backtest`·`review`·`p2`가 자동으로 잘라냅니다.
계획대로 P3이 끝날 때까지 마지막 구간은 열지 않습니다 (`--unlock-holdout`은 P3 최종 검증에서만).

### 데이터에 대해
- **histdata.com XAUUSD 1분봉**(금 현물)이 P2의 기본 데이터입니다. 원본 시각은 서머타임 없는
  미국 동부 표준시(UTC−5)라 UTC로 바꿔 저장합니다. 거래량 값은 0이지만 전략은 거래량을 쓰지 않습니다.
- `fetch ibkr`는 만기 지난 MGC 계약까지 받아 짝수 달(유동성 월물) 기준으로 이어 붙이고, 롤오버 가격 차이를
  과거 쪽에 더해(백어저스트) 롤오버가 가짜 갭·BOS로 보이지 않게 합니다. IBKR이 만기 계약 데이터를
  약 2년만 보관하므로 24개월이 한계입니다. **이 저장소의 개발 환경에는 TWS가 없어 실제 접속은 아직
  검증되지 않았습니다.** 처음 한 번은 결과 CSV를 직접 확인하세요.
- **PAXGUSDT**(바이낸스, 금 연동 토큰)는 무료로 받을 수 있는 P1 개발용 대용품입니다. 주말에도 거래되고
  스프레드·거래량이 CME 금과 다르므로 **이 데이터의 수익 숫자를 믿으면 안 됩니다.** 규칙이 의도대로
  작동하는지 보는 용도입니다.
- `fetch dukascopy --symbol XAUUSD`는 실제 금 현물 1분봉을 받지만 요청 제한(HTTP 429)이 심합니다.
  일별 파일을 `data/cache/`에 저장하므로 끊겨도 다시 실행하면 이어 받습니다.
- 직접 받은 다른 데이터(예: IBKR에서 내보낸 MGC 봉)도 CSV로 넣을 수 있습니다: `ts,open,high,low,close,volume`
  (`ts` = 봉 시작 시각, UTC 유닉스 초).

## 규칙 명세 (코드 = 이 표)

| 영상 표현 | 코드 정의 | 파일 |
|---|---|---|
| 고점·저점 | 좌우 `swing_n`봉보다 높은(낮은) 봉. **오른쪽 n봉이 닫힌 뒤에야 확정** (미래 참조 방지) | `structure.py` |
| 방향 | 상위 시간봉 최근 확정 스윙 2쌍: HH+HL = up, LH+LL = down, 그 외 none(매매 안 함) | `structure.py` |
| BOS | 직전 확정 스윙 고점 위에서 **몸통 마감** (꼬리 돌파는 무시), 스윙당 1회 | `structure.py` |
| 빈칸(FVG) | `high[i-2] < low[i]` (상승). 폭 ≥ `fvg_min_atr` × ATR | `fvg.py` |
| 어떤 빈칸을 보나 | 하위 시간봉 BOS를 만든 다리(직전 최저점 ~ BOS 봉) 안에서 생긴, 같은 방향의 빈칸만 | `signal.py` |
| 반응 | 첫 터치 후 `reaction_bars`봉 안에 **양봉이 빈칸 중간 위에서 마감** | `fvg.py`, `signal.py` |
| 빈칸 무효 | 빈칸 아래에서 마감 | `fvg.py` |
| 진입 | 반응 캔들 다음 봉 시가 (시장가). 비교용으로 `entry_mode = "limit_mid"`(빈칸 중간 지정가, `limit_valid_bars`봉 유효) | `backtest.py` |
| 손절 | 빈칸 하단 − `stop_buffer_atr` × ATR | `signal.py` |
| 목표 | 진입 + `rr`(3) × 위험폭 | `backtest.py` |
| 무효화(CHoCH) | 상위 시간봉 마지막 HL 아래에서 **하위 시간봉이 마감**하면 그 방향 신규 진입 중단. 새 스윙이 확정될 때까지 유지 | `signal.py` |
| 하나라도 비면 안 누른다 | 신호가 안 된 빈칸은 모두 `skip` 이벤트 + 사유로 기록 (= "참은 자리") | `signal.py` |

매도는 위의 거울상입니다.

## 백테스트 체결 규칙 (보수적)
- 신호 봉 다음 봉 **시가**에 진입: 시가 + 스프레드/2 + 슬리피지.
- 한 봉 안에서 손절과 목표가 둘 다 닿으면 **손실**로 처리합니다.
- 손절가를 건너뛰는 갭은 갭 시가로 체결합니다.
- 목표는 지정가로, 스프레드 절반만 냅니다. 수수료는 계약당 편도로 받습니다.
- 손절은 절대 넓히지 않습니다 (`execution.move_stop`이 넓히는 변경을 거부).

## 리스크 한도 (`risk.py`)
1회 위험 0.5%, 하루 −2R이면 그날 중단, 6연패면 정지(실거래는 사람이 확인 후 재개),
손절 폭이 왕복 비용의 8배 미만이면 건너뜀, 금요일 20:00 UTC~주말 진입 금지, 선택적으로 지표 발표 ±30분 금지.

## 실거래 잠금 (`execution.assert_live_allowed`)
다음이 **모두** 참이어야 합니다. 하나라도 빠지면 거부합니다.
1. `[general] mode = "live"`
2. `PABOT_LIVE_CONFIRM=I_ACCEPT_REAL_MONEY_RISK`
3. P4 모의매매 리포트 파일이 `{"passed": true}`
4. `STOP` 파일이 없음 (킬스위치)

IBKR 주문 어댑터는 P4에서 작성합니다. 지금은 일부러 없습니다.

## P1에서 확인할 것 (사람의 몫)
`review` 페이지의 카드마다 코드가 찍은 BOS, 빈칸, 반응, 무효화가 직접 차트를 볼 때의 판단과
같은지 "일치/불일치"로 표시하세요. 결과는 브라우저에 저장되고 JSON으로 내려받을 수 있습니다.
불일치가 많은 항목이 있으면 그 규칙의 정의를 고친 뒤 다시 돌립니다. 이 과정이 끝나기 전에는 P2의
수익 숫자를 해석하지 않습니다.
