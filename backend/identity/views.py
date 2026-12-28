import json
from django.conf import settings
from django.contrib.auth import authenticate, login, logout
from django.core.cache import cache
from django.http import JsonResponse, HttpResponseNotFound
from django.middleware.csrf import get_token
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST
from rest_framework.views import APIView
from rest_framework.response import Response
from .models import User
from .permissions import capabilities


@require_GET
@ensure_csrf_cookie
def session(request):
    user = request.user
    allowed = bool(capabilities(user))
    return JsonResponse({'csrfToken': get_token(request), 'environment': settings.APP_ENV,
                         'devLoginEnabled': settings.DEV_LOGIN_ENABLED and settings.APP_ENV == 'development',
                         'googleConfigured': settings.GOOGLE_CONFIGURED,
                         'user': {'id': user.pk, 'name': user.get_full_name() or user.username, 'role': user.role, 'capabilities': sorted(capabilities(user))} if allowed else None})


@require_POST
@csrf_protect
def dev_login(request):
    if settings.APP_ENV != 'development' or not settings.DEV_LOGIN_ENABLED:
        return HttpResponseNotFound()
    key = 'dev-login:' + request.META.get('REMOTE_ADDR', '')
    if cache.get(key, 0) >= 10:
        return JsonResponse({'detail': 'Too many attempts. Try again in five minutes.'}, status=429)
    try:
        data = json.loads(request.body)
        if (not isinstance(data, dict) or not isinstance(data.get('username'), str)
                or not isinstance(data.get('password'), str) or len(data['username']) > 150
                or len(data['password']) > 1024):
            raise ValueError
    except (ValueError, UnicodeDecodeError):
        return JsonResponse({'detail': 'Invalid request.'}, status=400)
    user = authenticate(request, username=data.get('username', ''), password=data.get('password', ''))
    if not user or not capabilities(user):
        cache.set(key, cache.get(key, 0) + 1, 300)
        return JsonResponse({'detail': 'Sign-in failed.'}, status=403)
    login(request, user)
    cache.delete(key)
    return JsonResponse({'detail': 'Signed in.'})


@require_POST
@csrf_protect
def sign_out(request):
    logout(request)
    return JsonResponse({'detail': 'Signed out.'})


class ActiveUsers(APIView):
    def get(self, request):
        return Response([{'id': u.pk, 'name': u.get_full_name() or u.username, 'can_receive_email': bool(u.email)} for u in User.objects.filter(is_active=True, approved=True).order_by('first_name', 'username')])
