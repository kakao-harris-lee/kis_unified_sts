"""공통 지표 계산기 패키지.

소비자는 필요한 하위 모듈을 직접 import 한다 — 선언형 필드 평가기는
``shared.indicators.fields``, 지표 엔진은 ``shared.indicators.engine``,
구형 계산기는 ``shared.indicators.{momentum,orderbook,volume,contracts,resolver}``.
이 패키지 초기화는 아무것도 import 하지 않는다: 재노출이 ``contracts`` →
``engine`` 경로로 TA-Lib backend 까지 끌어와 ``.fields`` 만 쓰는 CP-3 생산자도
그 비용을 냈다.
"""
