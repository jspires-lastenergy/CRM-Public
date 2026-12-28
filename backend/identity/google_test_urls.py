from django.urls import path
from django.views.generic import TemplateView
from allauth.socialaccount.providers.google.views import oauth2_login, oauth2_callback
urlpatterns = [
    path('accounts/google/login/', oauth2_login, name='google_login'),
    path('accounts/google/login/callback/', oauth2_callback, name='google_callback'),
    path('accounts/google/cancelled/', TemplateView.as_view(template_name='socialaccount/login_cancelled.html'), name='socialaccount_login_cancelled'),
]
