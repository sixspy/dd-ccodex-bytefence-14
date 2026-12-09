"""畸形字节流对抗编解码台入口。"""

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from backend.bytefence.db import connect, init_schema
from backend.bytefence.routes_cuts import router as cut_router
from backend.bytefence.routes_read import router as read_router
from backend.bytefence.seed import seed_all

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"


def bootstrap() -> None:
    conn = connect()
    try:
        init_schema(conn)
        count = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"]
        if int(count) == 0:
            seed_all(conn)
        # 切口 14：进程拉起即对半截日志执行甲口径恢复（可由 BYTEFENCE_WAL_AUTORECOVER=0 关闭）。
        try:
            from backend.bytefence.persist.decode_journal_wal import autorecover_on_boot

            autorecover_on_boot(conn, operator="process-restart")
        except Exception as exc:  # 恢复附加步骤不得阻止服务拉起
            print(f"[bytefence-14] startup journal recovery skipped: {exc}")
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    bootstrap()
    yield


def create_app() -> FastAPI:
    app = FastAPI(title="畸形字节流对抗编解码台", lifespan=lifespan)
    app.include_router(read_router)
    app.include_router(cut_router)
    app.mount("/", StaticFiles(directory=str(FRONTEND), html=True), name="ui")
    return app


app = create_app()