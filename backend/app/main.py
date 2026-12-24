"""Điểm khởi chạy trung tâm của ứng dụng FastAPI (100% Offline, không gọi CDN ngoài)."""

from fastapi import FastAPI
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from app.api.advisor import router as advisor_router
from app.api.incidents import router as incidents_router
from app.api.logs import router as logs_router
from app.api.routes import router as api_router
from app.core.config import settings

static_dir = settings.frontend_dir / "static"
local_swagger_js = static_dir / "swagger-ui" / "swagger-ui-bundle.js"
local_swagger_css = static_dir / "swagger-ui" / "swagger-ui.css"

# Trong chế độ Offline, tuyệt đối không dùng docs_url mặc định của FastAPI
# vì nó tải JS/CSS từ cdn.jsdelivr.net.
enable_default_cdn_docs = not settings.offline_mode

app = FastAPI(
    title=settings.app_name,
    version="0.1.0",
    openapi_url="/api/openapi.json",
    docs_url="/api/docs" if enable_default_cdn_docs else None,
    redoc_url=None,
)

app.include_router(api_router)
app.include_router(logs_router)
app.include_router(incidents_router)
app.include_router(advisor_router)

if static_dir.exists():
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

if settings.offline_mode and local_swagger_js.exists() and local_swagger_css.exists():

    @app.get("/api/docs", include_in_schema=False)
    def offline_swagger_ui() -> HTMLResponse:
        return get_swagger_ui_html(
            openapi_url=app.openapi_url or "/api/openapi.json",
            title=f"{settings.app_name} - Tài liệu API Nội bộ",
            swagger_js_url="/static/swagger-ui/swagger-ui-bundle.js",
            swagger_css_url="/static/swagger-ui/swagger-ui.css",
        )


@app.get("/", include_in_schema=False, response_model=None)
def serve_dashboard() -> FileResponse | dict[str, str]:
    index_file = settings.frontend_dir / "index.html"
    if index_file.exists():
        return FileResponse(str(index_file))
    return {"message": settings.app_name, "openapi_url": "/api/openapi.json"}
