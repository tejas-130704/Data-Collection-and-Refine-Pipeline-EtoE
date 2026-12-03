"""Pipeline control UI. Mount with: app.register_blueprint(create_blueprint(BASE_DIR, PIPELINE_ROOT))"""
from .auth import admin_required
from .core.ctx import Context


def create_blueprint(base_dir, pipeline_root, url_prefix="/pipeline", auth_hook=None, mock=False,
                     python=None, start_scheduler=True):
    from .api.routes import create_blueprint as _mk
    cx = Context(base_dir, pipeline_root, mock=mock, python=python)
    bp = _mk(cx, url_prefix, auth_hook or admin_required)
    bp.ctx = cx
    if start_scheduler:
        cx.scheduler.start()
    return bp
