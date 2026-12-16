import json
from functools import wraps

from flask import Response, jsonify, make_response, request, g

from quads.config import Config
from quads.server.models import Role, User, db
from quads.server.sentry import capture_exception, set_user_context


def parse_int_or_response(value, resource_name):
    """Parse a path ID, returning a 400 JSON response when it is not an integer."""
    try:
        return int(value), None
    except (TypeError, ValueError):
        response = {
            "status_code": 400,
            "error": "Bad Request",
            "message": f"Invalid {resource_name} id: {value}",
        }
        return None, make_response(jsonify(response), 400)


def is_valid_domain(email_address):
    domain = Config.get("domain")
    if not domain:
        return True
    parts = email_address.split("@")
    return len(parts) == 2 and parts[1] == domain


def check_access(roles):
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs) -> Response:
            if "Authorization" in request.headers:
                auth_value = request.headers["Authorization"].split(" ")
                if len(auth_value) < 2:
                    response = {
                        "message": "Authorization header malformed",
                        "error": "Bad Request",
                    }
                    return Response(response=json.dumps(response), status=400)

                if auth_value[0].lower() == "bearer":
                    try:
                        token_value = auth_value[1]
                        if token_value.startswith("qat_"):
                            from quads.server.dao.api_token import ApiTokenDao

                            current_user = ApiTokenDao.authenticate_token(token_value)
                            if current_user is None:
                                response = {
                                    "message": "Invalid API token!",
                                    "error": "Unauthorized",
                                }
                                return Response(response=json.dumps(response), status=401)
                        else:
                            username = User.decode_auth_token(token_value)
                            current_user = db.session.query(User).filter(User.email == username).first()
                            if current_user is None:
                                response = {
                                    "message": "Invalid Authentication token!",
                                    "error": "Unauthorized",
                                }
                                return Response(response=json.dumps(response), status=401)
                        if not current_user.active:
                            response = {
                                "message": "Account is disabled",
                                "error": "Forbidden",
                            }
                            return Response(response=json.dumps(response), status=403)
                    except Exception as e:
                        capture_exception(e)
                        response = {
                            "message": "Something went wrong",
                            "error": str(e),
                        }
                        return Response(response=json.dumps(response), status=500)

                if auth_value[0].lower() == "basic":
                    if request.authorization is None:
                        response = {
                            "message": "Authorization header malformed",
                            "error": "Bad Request",
                        }
                        return Response(response=json.dumps(response), status=400)
                    try:
                        username = request.authorization["username"]
                        password = request.authorization["password"]
                        current_user = db.session.query(User).filter(User.email == username).first()
                        if current_user is None:
                            response = {
                                "message": "Invalid Credentials!",
                                "error": "Unauthorized",
                            }
                            return Response(response=json.dumps(response), status=401)
                        if not current_user.verify_password(password):
                            response = {
                                "message": "Invalid Credentials!",
                                "error": "Unauthorized",
                            }
                            return Response(response=json.dumps(response), status=401)
                        if not current_user.active:
                            response = {
                                "message": "Account is disabled",
                                "error": "Forbidden",
                            }
                            return Response(response=json.dumps(response), status=403)
                    except Exception as e:
                        capture_exception(e)
                        response = {
                            "message": "Something went wrong",
                            "error": str(e),
                        }
                        return Response(response=json.dumps(response), status=500)

                has_role = False
                for role in roles:
                    role_obj = db.session.query(Role).filter(Role.name == role).first()
                    if role_obj in current_user.roles:
                        has_role = True
                if not has_role:
                    response = {
                        "message": "You don't have the permission to access the requested resource",
                        "error": "Forbidden",
                    }
                    return Response(response=json.dumps(response), status=403)
            else:
                response = {
                    "message": "Missing authentication data",
                    "error": "Bad Request",
                }
                return Response(response=json.dumps(response), status=400)
            g.current_user = current_user
            set_user_context(current_user)
            return f(*args, **kwargs)

        return decorated_function

    return decorator
