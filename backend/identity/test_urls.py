from django.urls import path
from config.urls import urlpatterns as base
from identity.views import dev_login
urlpatterns = [*base, path('api/dev-login/', dev_login)]
