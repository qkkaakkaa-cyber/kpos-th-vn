"""Serve the web UI and the iOS app's API (/api/mobile/v1) from one process.

News jobs are supervised in-process, so the app's API must share the web
UI's process. Start with:  streamlit run webui/server.py [same flags as Main.py]
"""

import os
import sys
from pathlib import Path

root_dir = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
if root_dir in sys.path:
    sys.path.remove(root_dir)
sys.path.insert(0, root_dir)

from streamlit.starlette import App
from starlette.exceptions import HTTPException
from starlette.responses import RedirectResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from app.services.kpos_admin import routes as admin_routes
from app.services.kpos_workspaces import routes as workspace_routes
from app.services.mobile_api import routes
from app.services.mobile_brain import routes as brain_routes
from app.services.mobile_editor_tools import routes as editor_tools_routes
from app.services.mobile_download import routes as download_routes
from app.services.mobile_tiktok_monitor import routes as tiktok_monitor_routes
from app.services.mobile_oneclick import routes as oneclick_routes
from app.services.mobile_facebook import routes as facebook_routes
from app.services.mobile_postiz import routes as postiz_routes
from app.services.mobile_visuals import routes as visuals_routes
from app.services.mobile_tuwen import routes as tuwen_routes

class KposFrontend(StaticFiles):
    async def get_response(self, path, scope):
        try:
            return await super().get_response(path, scope)
        except HTTPException as exc:
            if exc.status_code != 404 or Path(path).suffix or path.startswith("assets/"):
                raise
            return await super().get_response("index.html", scope)


async def kpos_frontend_root(request):
    return RedirectResponse(request.url.replace(path=request.url.path + "/"))


frontend_dist = Path(__file__).resolve().parent / "kpos-web" / "dist"
frontend_routes = []
if (frontend_dist / "index.html").is_file():
    frontend_routes = [
        Route("/pc", kpos_frontend_root),
        Mount("/pc", KposFrontend(directory=frontend_dist, html=True)),
    ]

admin_dist = Path(__file__).resolve().parent / "kpos-admin" / "dist"
if (admin_dist / "index.html").is_file():
    frontend_routes.extend([
        Route("/admin-api/console", kpos_frontend_root),
        Mount("/admin-api/console", KposFrontend(directory=admin_dist, html=True)),
    ])

app = App("Main.py", routes=[*workspace_routes, *admin_routes, *routes, *brain_routes, *editor_tools_routes,
                             *download_routes, *tiktok_monitor_routes, *oneclick_routes, *facebook_routes, *postiz_routes, *visuals_routes,
                             *tuwen_routes, *frontend_routes])

if os.environ.get("KPOS_WORKSPACE") == "th":
    from app.services import instagram_royal, mobile_api, mobile_works, tiktok_autoworks

    mobile_works.start_review_recovery(mobile_api._tasks_root())
    tiktok_autoworks.start()
    instagram_royal.start()
