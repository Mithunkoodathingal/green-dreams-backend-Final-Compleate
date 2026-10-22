from django.contrib.auth import authenticate, login, logout
from django.middleware.csrf import get_token
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from django.utils.decorators import method_decorator
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Role
from .permissions import role_of


def session_payload(request):
    user = request.user
    data = {
        "id": str(user.id),
        "name": user.display_name,
        "role": user.role,
        "expiresAt": int(request.session.get_expiry_date().timestamp() * 1000),
    }
    if user.role == Role.AGENT:
        data["agentId"] = str(user.id)
    if user.role == Role.PANCHAYATH_USER and user.panchayath_id:
        data["panchayathId"] = str(user.panchayath_id)
    return data


@method_decorator(ensure_csrf_cookie, name="dispatch")
class CsrfView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        return Response({"csrfToken": get_token(request)})

    post = get


@method_decorator(csrf_protect, name="dispatch")
class LoginView(APIView):
    permission_classes = [AllowAny]
    throttle_scope = "login"

    def get_throttles(self):
        from rest_framework.throttling import ScopedRateThrottle
        return [ScopedRateThrottle()]

    def post(self, request):
        email = str(request.data.get("email", "")).strip().lower()
        password = str(request.data.get("password", ""))
        if not email or not password:
            return Response({"detail": "Email and password are required."}, status=400)
        user = authenticate(request, email=email, password=password)
        if user is None:
            return Response({"detail": "Invalid email or password."}, status=400)
        if role_of(user) is None:
            return Response({"detail": "This account has no recognised role."}, status=403)
        login(request, user)
        return Response(session_payload(request))


class LogoutView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        logout(request)
        return Response(status=status.HTTP_204_NO_CONTENT)


class MeView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if role_of(request.user) is None:
            return Response({"detail": "This account has no recognised role."}, status=403)
        return Response(session_payload(request))
