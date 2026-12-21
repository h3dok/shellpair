import threading
import time
from collections import deque

from django.contrib.auth import authenticate, get_user_model, login, logout
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.views.decorators.csrf import ensure_csrf_cookie
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response


@api_view(["GET"])
@permission_classes([AllowAny])
def health(request: Request) -> Response:
    return Response({"status": "ok"})


@api_view(["GET"])
@permission_classes([AllowAny])
@ensure_csrf_cookie
def csrf(request: Request) -> Response:
    """Sets the `csrftoken` cookie; the SPA echoes it back in X-CSRFToken."""
    return Response(status=status.HTTP_204_NO_CONTENT)


# Failed sign-ins of the last LOGIN_WINDOW seconds, for the whole instance (one user; in-process,
# the backend has one worker). After LOGIN_MAX_FAILS of them sign-in is refused until the oldest
# one is LOGIN_WINDOW old: guessing a password takes years, the owner waits minutes at most.
LOGIN_MAX_FAILS = 10
LOGIN_WINDOW = 15 * 60
_failures: deque[float] = deque()
_failures_lock = threading.Lock()


def _locked_for() -> int:
    """Seconds sign-in stays refused; 0 when it is open."""
    now = time.monotonic()
    with _failures_lock:
        while _failures and _failures[0] <= now - LOGIN_WINDOW:
            _failures.popleft()
        if len(_failures) < LOGIN_MAX_FAILS:
            return 0
        return int(_failures[0] + LOGIN_WINDOW - now) + 1


@api_view(["POST"])
@permission_classes([AllowAny])
def login_view(request: Request) -> Response:
    wait = _locked_for()
    if wait:
        minutes = (wait + 59) // 60
        return Response(
            {"detail": f"Too many failed sign-ins. Try again in {minutes} min."},
            status=status.HTTP_429_TOO_MANY_REQUESTS,
            headers={"Retry-After": str(wait)},
        )
    user = authenticate(
        request, username=request.data.get("username"), password=request.data.get("password")
    )
    if user is None:
        with _failures_lock:
            _failures.append(time.monotonic())
        return Response({"detail": "Invalid credentials."}, status=status.HTTP_400_BAD_REQUEST)
    login(request._request, user)
    return Response(_user_payload(user))


_setup_lock = threading.Lock()  # one backend worker, see AGENTS.md


@api_view(["GET", "POST"])
@permission_classes([AllowAny])
def setup(request: Request) -> Response:
    """Creates the first user from the web. Works only while there are no users at all."""
    User = get_user_model()
    if request.method == "GET":
        return Response({"needs_setup": not User.objects.exists()})
    username = str(request.data.get("username") or "").strip()
    password = request.data.get("password") or ""
    with _setup_lock:
        if User.objects.exists():
            return Response({"detail": "Already set up."}, status=status.HTTP_404_NOT_FOUND)
        if not username:
            return Response({"detail": "Username is required."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            validate_password(password, User(username=username))
        except ValidationError as e:
            return Response({"detail": " ".join(e.messages)}, status=status.HTTP_400_BAD_REQUEST)
        user = User.objects.create_superuser(username, password=password)
    login(request._request, user)
    return Response(_user_payload(user), status=status.HTTP_201_CREATED)


@api_view(["POST"])
def logout_view(request: Request) -> Response:
    logout(request._request)
    return Response(status=status.HTTP_204_NO_CONTENT)


@api_view(["GET"])
def me(request: Request) -> Response:
    return Response(_user_payload(request.user))


def _user_payload(user) -> dict:
    return {"id": user.id, "username": user.get_username()}
