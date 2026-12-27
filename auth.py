"""API-key checks for admin and project routes, and project ownership."""
from functools import wraps

from flask import abort, request


def admin_key_required(f):
    """Middleware to require Master API Key (apikey) in headers."""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        from database import verify_master_key
        api_key = request.headers.get("apikey")
        if not api_key:
            abort(401, description="Missing apikey header (Master Key required)")
        
        admin = verify_master_key(api_key)
        if not admin:
            abort(401, description="Invalid Master API Key")
        
        request.admin_id = admin.get("adminId")
        # Pass the admin object to the route
        return f(admin, *args, **kwargs)
    return decorated_function


def project_key_required(f):
    """Middleware to require Project API Key (x-apikey) in headers."""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        from database import db
        import hashlib
        x_api_key = request.headers.get("x-apikey")
        if not x_api_key:
            abort(401, description="Missing x-apikey header")
        
        hashed_key = hashlib.sha256(x_api_key.encode()).hexdigest()
        
        # Find the admin who owns this key AND identify the specific project
        admin = db["admindetails"].find_one({"projectKeys.hashedKey": hashed_key})
        if not admin:
            abort(401, description="Invalid or unauthorized Project API Key")
        
        # Extract the specific projectId linked to this key
        project_id = next((pk["projectId"] for pk in admin["projectKeys"] if pk["hashedKey"] == hashed_key), None)
        
        request.admin_id = admin.get("adminId")
        request.project_id = project_id

        # Pass admin and project_id to the route
        return f(admin, project_id, *args, **kwargs)
    return decorated_function


def owned_project(admin_doc, project_id):
    """The project if this admin owns it, else 404 (without saying it exists)."""
    from database import db
    project = db["adminprojects"].find_one(
        {"projectId": project_id, "adminId": admin_doc["adminId"]}
    )
    if not project:
        abort(404, description="Project not found")
    return project
