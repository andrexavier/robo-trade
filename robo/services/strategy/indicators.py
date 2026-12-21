from abc import ABC, abstractmethod
from collections import deque
from decimal import Decimal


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
