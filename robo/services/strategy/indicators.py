from abc import ABC, abstractmethod
from collections import deque
from datetime import date
from decimal import Decimal

from robo.domain.market import Candle


class MovingAverage(ABC):
    """Média incremental; value fica None até ter `period` valores."""

    def __init__(self, period: int):
        self.period = period
        self.value: Decimal | None = None

    @abstractmethod
    def add(self, price: Decimal) -> Decimal | None: ...


class SimpleMovingAverage(MovingAverage):
    def __init__(self, period: int):
        super().__init__(period)
        self._window: deque[Decimal] = deque(maxlen=period)

    def add(self, price: Decimal) -> Decimal | None:
        self._window.append(price)
        if len(self._window) == self.period:
            self.value = sum(self._window, Decimal("0")) / self.period
        return self.value


class ExponentialMovingAverage(MovingAverage):
    """Começa com a média simples dos primeiros `period` valores, como nas plataformas."""

    def __init__(self, period: int):
        super().__init__(period)
        self._alpha = Decimal(2) / (period + 1)
        self._seed: list[Decimal] = []

    def add(self, price: Decimal) -> Decimal | None:
        if self.value is None:
            self._seed.append(price)
            if len(self._seed) == self.period:
                self.value = sum(self._seed, Decimal("0")) / self.period
            return self.value
        self.value = self.value + self._alpha * (price - self.value)
        return self.value


class RelativeStrengthIndex:
    """IFR de Wilder; value fica None até ter `period` variações."""

    def __init__(self, period: int):
        self.period = period
        self.value: Decimal | None = None
        self._previous: Decimal | None = None
        self._gains: list[Decimal] = []
        self._losses: list[Decimal] = []
        self._avg_gain: Decimal | None = None
        self._avg_loss: Decimal | None = None

    def add(self, price: Decimal) -> Decimal | None:
        previous, self._previous = self._previous, price
        if previous is None:
            return None
        change = price - previous
        gain, loss = max(change, Decimal("0")), max(-change, Decimal("0"))
        if self._avg_gain is None:
            self._gains.append(gain)
            self._losses.append(loss)
            if len(self._gains) < self.period:
                return None
            self._avg_gain = sum(self._gains, Decimal("0")) / self.period
            self._avg_loss = sum(self._losses, Decimal("0")) / self.period
        else:
            self._avg_gain = (self._avg_gain * (self.period - 1) + gain) / self.period
            self._avg_loss = (self._avg_loss * (self.period - 1) + loss) / self.period
        if self._avg_loss == 0:
            self.value = Decimal("100")
        else:
            strength = self._avg_gain / self._avg_loss
            self.value = Decimal("100") - Decimal("100") / (1 + strength)
        return self.value


class BollingerBands:
    """Média simples com bandas a `width` desvios padrão."""

    def __init__(self, period: int, width: Decimal):
        self.period = period
        self.width = width
        self._window: deque[Decimal] = deque(maxlen=period)
        self.middle: Decimal | None = None
        self.upper: Decimal | None = None
        self.lower: Decimal | None = None

    def add(self, price: Decimal) -> bool:
        """Devolve True quando as bandas já estão prontas."""
        self._window.append(price)
        if len(self._window) < self.period:
            return False
        mean = sum(self._window, Decimal("0")) / self.period
        variance = sum(((p - mean) ** 2 for p in self._window), Decimal("0")) / self.period
        deviation = variance.sqrt()
        self.middle = mean
        self.upper = mean + self.width * deviation
        self.lower = mean - self.width * deviation
        return True


class SessionVwap:
    """Preço médio ponderado pelo volume, recomeçando a cada pregão."""

    def __init__(self) -> None:
        self.value: Decimal | None = None
        self._session: date | None = None
        self._price_volume = Decimal("0")
        self._volume = 0

    def add(self, candle: Candle) -> Decimal:
        session = candle.start.date()
        if session != self._session:
            self._session = session
            self._price_volume = Decimal("0")
            self._volume = 0
        volume = max(candle.volume, 1)  # dado sem volume vira média simples dos preços típicos
        typical = (candle.high + candle.low + candle.close) / 3
        self._price_volume += typical * volume
        self._volume += volume
        self.value = self._price_volume / self._volume
        return self.value

    @property
    def session(self) -> date | None:
        return self._session


class DonchianChannel:
    """Máxima e mínima dos últimos `period` candles, sem contar o atual."""

    def __init__(self, period: int):
        self.period = period
        self._highs: deque[Decimal] = deque(maxlen=period)
        self._lows: deque[Decimal] = deque(maxlen=period)
        self.upper: Decimal | None = None
        self.lower: Decimal | None = None

    def add(self, candle: Candle) -> bool:
        """Atualiza com o candle fechado; devolve True se havia canal pronto antes dele."""
        ready = len(self._highs) == self.period
        if ready:
            self.upper = max(self._highs)
            self.lower = min(self._lows)
        self._highs.append(candle.high)
        self._lows.append(candle.low)
        return ready
