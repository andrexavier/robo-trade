from datetime import datetime, timedelta

from robo.domain.market import Candle, Tick


class CandleAggregator:
    """Monta candles de tamanho fixo a partir dos ticks."""

    def __init__(self, timeframe: timedelta = timedelta(minutes=5)):
        self.timeframe = timeframe
        self.current: Candle | None = None

    def _bucket_start(self, moment: datetime) -> datetime:
        midnight = moment.replace(hour=0, minute=0, second=0, microsecond=0)
        elapsed = moment - midnight
        return midnight + (elapsed // self.timeframe) * self.timeframe

    def add(self, tick: Tick) -> Candle | None:
        """Atualiza o candle atual; devolve o candle anterior quando ele fecha."""
        bucket = self._bucket_start(tick.time)
        if self.current is not None and self.current.start == bucket:
            self.current.update(tick)
            return None
        closed = self.current
        self.current = Candle(
            start=bucket,
            open=tick.price,
            high=tick.price,
            low=tick.price,
            close=tick.price,
            volume=tick.volume,
        )
        return closed
