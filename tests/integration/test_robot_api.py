import asyncio
from collections.abc import AsyncGenerator, Iterator
from datetime import timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import patch

import pytest
from fastapi import status
from httpx import AsyncClient

from robo.domain.engine import EngineState
from robo.domain.enums import Asset, Side
from robo.domain.market import Tick
from robo.domain.risk import LockReason
from robo.main import app
from robo.models.trade import Trade
from robo.repositories.engine_event import EngineEventRepository
from robo.repositories.trade import TradeRepository
from robo.repositories.trading_day import TradingDayRepository
from robo.services.runtime import CLIENT_QUEUE_SIZE, RobotRuntime
from tests.conftest import RollbackDBManager

LOCKING_SEED = 4  # neste pregão simulado a estratégia bate a meta


class Feed:
    """Entrega ticks do mercado simulado como o runner faria, sob controle do teste."""

    def __init__(self, runtime: RobotRuntime):
        self.runtime = runtime
        self._ticks: Iterator[Tick] = runtime.market.ticks()

    async def ticks(self, count: int) -> None:
        for _ in range(count):
            tick = next(self._ticks)
            async with self.runtime.engine.lock:
                await self.runtime.broker.on_tick(tick)
                await self.runtime.engine.handle_tick(tick)


async def make_runtime(db: RollbackDBManager, seed: int = LOCKING_SEED) -> RobotRuntime:
    runtime = RobotRuntime(db.session_factory, speed=None, seed=seed, autostart_feed=False)
    await runtime.startup()
    app.state.runtime = runtime
    return runtime


@pytest.fixture
async def runtime(test_db_manager: RollbackDBManager) -> AsyncGenerator[RobotRuntime, None]:
    runtime = await make_runtime(test_db_manager)
    yield runtime
    await runtime.shutdown()


async def run_full_day(runtime: RobotRuntime) -> None:
    await runtime.runner.run(speed=None)


@pytest.mark.integration
class TestRobotApi:
    class TestStatus:
        async def test_initial_status(self, test_client: AsyncClient, runtime):
            response = await test_client.get("/robot/status")
            assert response.status_code == status.HTTP_200_OK

            data = response.json()
            assert data["state"] == "IDLE"
            assert data["simulated"] is True
            assert data["last_price"] is None
            assert data["trades_count"] == 0
            assert data["config"]["risk"]["daily_target"] == "200"
            assert data["config"]["engine"]["stop_points"] == "150"

        async def test_status_follows_market(self, test_client: AsyncClient, runtime):
            await Feed(runtime).ticks(600)
            data = (await test_client.get("/robot/status")).json()
            assert data["last_price"] is not None
            assert data["current_candle"] is not None
            assert len((await test_client.get("/robot/candles")).json()) == 2

    class TestCommands:
        async def test_start_pause_flatten(self, test_client: AsyncClient, runtime):
            await Feed(runtime).ticks(1)
            assert (await test_client.post("/robot/start")).json()["state"] == "RUNNING"
            assert (await test_client.post("/robot/pause")).json()["state"] == "PAUSED"

            again = await test_client.post("/robot/pause")
            assert again.status_code == status.HTTP_409_CONFLICT

            assert (await test_client.post("/robot/flatten")).json()["state"] == "STOPPED"

        async def test_commands_are_logged(
            self, test_client: AsyncClient, runtime, test_db_manager
        ):
            await test_client.post("/robot/start")
            events = (await test_client.get("/robot/events")).json()
            assert events[-1]["type"] == "STATE"
            assert events[-1]["message"] == "Iniciado"

    class TestConfig:
        async def test_configure_persists(self, test_client: AsyncClient, runtime, test_db_manager):
            config = {
                "engine": {"asset": "WIN", "quantity": 2, "partial_quantity": 1},
                "risk": {"daily_target": "300", "daily_loss_limit": "150"},
            }
            response = await test_client.put("/robot/config", json=config)
            assert response.status_code == status.HTTP_200_OK
            assert response.json()["config"]["risk"]["daily_target"] == "300"
            assert runtime.engine.risk.config.daily_loss_limit == Decimal("150")

            session = test_db_manager.get_session()
            day = await TradingDayRepository(session).get_by_id(runtime.day_id)
            assert day is not None
            assert day.risk_config["daily_target"] == "300"

        async def test_rejects_invalid_config(self, test_client: AsyncClient, runtime):
            response = await test_client.put("/robot/config", json={"risk": {"daily_target": "0"}})
            assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

        async def test_rejects_config_while_running(self, test_client: AsyncClient, runtime):
            await test_client.post("/robot/start")
            response = await test_client.put("/robot/config", json={})
            assert response.status_code == status.HTTP_409_CONFLICT

        async def test_switch_asset_before_trading(self, test_client: AsyncClient, runtime):
            response = await test_client.put("/robot/config", json={"engine": {"asset": "WDO"}})
            assert response.status_code == status.HTTP_200_OK
            assert runtime.engine.asset is Asset.WDO
            assert runtime.market.asset is Asset.WDO
            assert response.json()["config"]["engine"]["stop_points"] == "2"

    class TestPersistence:
        async def test_trades_events_and_day_result_are_saved(
            self, test_client: AsyncClient, runtime, test_db_manager
        ):
            await runtime.engine.start()
            await run_full_day(runtime)

            trades = (await test_client.get("/robot/trades")).json()
            assert len(trades) == len(runtime.engine.trades) > 0
            assert all(not t["is_open"] for t in trades)
            assert all(t["exit_price"] is not None for t in trades)
            assert trades[0]["reason"].startswith("EMA 9/21")

            session = test_db_manager.get_session()
            day = await TradingDayRepository(session).get_by_id(runtime.day_id)
            position = await runtime.broker.get_position(runtime.engine.asset)
            assert day is not None
            assert day.realized_net == position.realized_net
            assert day.realized_net == sum(Decimal(t["result_net"]) for t in trades)

            events = await EngineEventRepository(session).list_recent(runtime.day_id, 1000)
            assert len(events) == len(runtime.engine.events)

        async def test_restart_keeps_daily_lock(
            self, test_client: AsyncClient, runtime, test_db_manager
        ):
            """Travou, reiniciou o servidor: continua travado e o Iniciar segue bloqueado."""
            await runtime.engine.start()
            await run_full_day(runtime)
            assert runtime.engine.state is EngineState.LOCKED

            restarted = await make_runtime(test_db_manager)

            assert restarted.engine.state is EngineState.LOCKED
            assert restarted.engine.risk.state.lock_reason is LockReason.TARGET_HIT
            response = await test_client.post("/robot/start")
            assert response.status_code == status.HTTP_409_CONFLICT

        async def test_restart_carries_realized_result_into_risk(
            self, test_client: AsyncClient, runtime, test_db_manager
        ):
            """Perda antes do reinício continua contando no limite do dia."""
            session = test_db_manager.get_session()
            day = await TradingDayRepository(session).get_by_id(runtime.day_id)
            assert day is not None
            day.realized_net = Decimal("-150")
            day.trades_count = 3
            await session.flush()

            restarted = await make_runtime(test_db_manager)
            await Feed(restarted).ticks(1)

            data = (await test_client.get("/robot/status")).json()
            assert data["realized_net"] == "-150.00"
            assert data["trades_count"] == 3
            assert data["loss_progress"] == pytest.approx(0.75)
            snapshot = await restarted.engine.snapshot()
            assert snapshot.total == Decimal("-150")

        async def test_restart_relocks_from_result_when_lock_was_not_saved(
            self, test_client: AsyncClient, runtime, test_db_manager
        ):
            """Se a gravação da trava falhou, o resultado do dia trava de novo no reinício."""
            session = test_db_manager.get_session()
            day = await TradingDayRepository(session).get_by_id(runtime.day_id)
            assert day is not None
            day.realized_net = Decimal("-200")
            day.lock_reason = None
            await session.flush()

            restarted = await make_runtime(test_db_manager)

            assert restarted.engine.state is EngineState.LOCKED
            assert restarted.engine.risk.state.lock_reason is LockReason.LOSS_LIMIT
            response = await test_client.post("/robot/start")
            assert response.status_code == status.HTTP_409_CONFLICT

        async def test_restart_closes_trade_left_open(
            self, test_client: AsyncClient, runtime, test_db_manager
        ):
            session = test_db_manager.get_session()
            await TradeRepository(session).create(
                Trade(
                    trading_day_id=runtime.day_id,
                    number=1,
                    side=Side.BUY,
                    quantity=2,
                    entry_price=Decimal("130000"),
                    entry_time=runtime.market.start,
                    reason="teste",
                )
            )

            await make_runtime(test_db_manager)

            trades = (await test_client.get("/robot/trades")).json()
            assert trades[0]["is_open"] is False
            events = (await test_client.get("/robot/events")).json()
            assert "encerrada no reinício" in events[-1]["message"]

        async def test_recorder_retries_failed_write(self, runtime):
            calls = 0
            original = runtime.recorder._save

            async def _flaky(event):
                nonlocal calls
                calls += 1
                if calls == 1:
                    raise RuntimeError("banco piscou")
                await original(event)

            with (
                patch.object(runtime.recorder, "_save", _flaky),
                patch("robo.services.recorder.RETRY_DELAY", 0),
            ):
                await runtime.engine.start()

            assert calls == 2

        async def test_restart_continues_trade_numbering(
            self, test_client: AsyncClient, runtime, test_db_manager
        ):
            await runtime.engine.start()
            await run_full_day(runtime)
            saved = len(runtime.engine.trades)

            restarted = await make_runtime(test_db_manager)
            assert restarted.engine._trades_before == saved

    class TestSimulation:
        async def test_new_day_releases_lock(self, test_client: AsyncClient, runtime):
            await runtime.engine.start()
            await run_full_day(runtime)
            first_date = runtime.session_date

            response = await test_client.post("/robot/simulation/new-day")
            assert response.status_code == status.HTTP_200_OK
            data = response.json()
            assert data["state"] == "IDLE"
            assert data["lock_reason"] is None
            assert runtime.session_date == first_date + timedelta(days=1)
            assert (await test_client.post("/robot/start")).status_code == status.HTTP_200_OK

        async def test_new_day_requires_stopped_robot(self, test_client: AsyncClient, runtime):
            await test_client.post("/robot/start")
            response = await test_client.post("/robot/simulation/new-day")
            assert response.status_code == status.HTTP_409_CONFLICT

        async def test_set_speed(self, test_client: AsyncClient, runtime):
            response = await test_client.put("/robot/simulation/speed", json={"speed": 120})
            assert response.json()["speed"] == 120
            assert runtime.runner.speed == 120

        async def test_rejects_invalid_speed(self, test_client: AsyncClient, runtime):
            response = await test_client.put("/robot/simulation/speed", json={"speed": 0})
            assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT


class FakeWebSocket:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def accept(self) -> None: ...

    async def send_json(self, message: dict[str, Any]) -> None:
        self.sent.append(message)


async def settle() -> None:
    """Dá a vez às tarefas que enviam para as telas."""
    for _ in range(5):
        await asyncio.sleep(0)


@pytest.mark.integration
class TestRealtime:
    async def test_connect_sends_status_then_events(self, runtime):
        websocket = FakeWebSocket()
        await runtime.connect(websocket)  # type: ignore[arg-type]
        await settle()
        assert websocket.sent[0]["type"] == "status"

        await runtime.engine.start()
        await settle()
        assert websocket.sent[-1]["type"] == "event"
        assert websocket.sent[-1]["data"]["message"] == "Iniciado"

    async def test_broken_socket_is_dropped(self, runtime):
        class Broken(FakeWebSocket):
            async def send_json(self, message: dict[str, Any]) -> None:
                raise RuntimeError("conexão caiu")

        websocket = Broken()
        await runtime.connect(websocket)  # type: ignore[arg-type]
        await settle()
        assert websocket not in runtime._clients
        await runtime.engine.start()
        assert runtime.engine.state is EngineState.RUNNING

    async def test_stalled_screen_never_blocks_the_robot(self, runtime):
        """Tela que parou de ler: o robô segue e a tela é desconectada quando a fila enche."""

        class Stalled(FakeWebSocket):
            async def send_json(self, message: dict[str, Any]) -> None:
                await asyncio.Event().wait()  # nunca termina

        websocket = Stalled()
        await runtime.connect(websocket)  # type: ignore[arg-type]
        await runtime.engine.start()
        async with asyncio.timeout(2):
            for _ in range(CLIENT_QUEUE_SIZE + 5):
                await runtime._on_event(runtime.engine.events[-1])
        assert websocket not in runtime._clients
