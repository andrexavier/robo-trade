from collections.abc import Sequence

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from robo.core.logging import log_error
from robo.db.base import BaseModel
from robo.db.query import with_query_timeout


class BaseRepository[ModelT: BaseModel]:
    """Erros de banco sempre sobem: um robô de trade não pode ler falha como "sem dados"."""

    def __init__(self, session: AsyncSession, model: type[ModelT]):
        self.session = session
        self.model = model

    def get_select(self) -> Select:
        """Select base do modelo; sobrescrever para eager loading."""
        return select(self.model)

    async def get_by_id(self, obj_id: int) -> ModelT | None:
        if not obj_id:
            return None
        try:
            statement = self.get_select().where(self.model.id == obj_id)
            result = await with_query_timeout(self.session.execute(statement))
            return result.unique().scalars().first()
        except Exception as e:
            log_error(f"Error getting {self.model.__name__} by id {obj_id}: {e}")
            raise

    async def list_all(self) -> Sequence[ModelT]:
        try:
            result = await with_query_timeout(self.session.scalars(self.get_select()))
            return list(result)
        except Exception as e:
            log_error(f"Error listing {self.model.__name__}: {e}")
            raise

    async def create(self, entity: ModelT) -> ModelT:
        try:
            self.session.add(entity)
            await self.session.flush([entity])
            return entity
        except Exception as e:
            log_error(f"Error creating {self.model.__name__}: {e}")
            raise

    async def update(self, entity: ModelT) -> ModelT:
        try:
            await self.session.flush()
            return entity
        except Exception as e:
            log_error(f"Error updating {self.model.__name__}: {e}")
            raise

    async def delete(self, obj_id: int) -> bool:
        if not obj_id:
            return False
        try:
            obj = await self.session.get(self.model, obj_id)
            if obj is None:
                return False
            await self.session.delete(obj)
            await self.session.flush()
            return True
        except Exception as e:
            log_error(f"Error deleting {self.model.__name__} with id {obj_id}: {e}")
            raise
