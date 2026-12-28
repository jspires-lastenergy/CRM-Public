from django.conf import settings
from django.db import connection
from django.http import JsonResponse
from django.urls import path, re_path
from django.views.generic import TemplateView
from identity import views as identity
from crm import views as crm
from crm import feature_views as features
from crm import importing, intake
from crm import dashboard, reporting, exporting, calendar, name_links
from crm import opportunities, workbook_import, deletion, import_upload
from identity.admin_api import UserAccessDetail, UserAccessList, UserAccessHistory
from identity.invitations import InvitationList, InvitationRevoke, prepare_invitation
from identity.gmail import GmailStatus, GmailConnect, gmail_callback


def live(request):
    return JsonResponse({'status': 'ok'})


def ready(request):
    try:
        with connection.cursor() as cursor:
            cursor.execute('SELECT 1')
        return JsonResponse({'status': 'ready'})
    except Exception:
        return JsonResponse({'status': 'unavailable'}, status=503)


def google_unavailable(request):
    return JsonResponse({'detail': 'Google sign-in is not configured.'}, status=503)


urlpatterns = [
    path('health/live/', live), path('health/ready/', ready),
    path('api/session/', identity.session), path('api/logout/', identity.sign_out),
    path('api/gmail/', GmailStatus.as_view()), path('api/gmail/connect/', GmailConnect.as_view()),
    path('accounts/google/gmail/callback/', gmail_callback),
    path('api/report-deliveries/<uuid:pk>/retry/', reporting.RetryDelivery.as_view()),
    path('api/users/', identity.ActiveUsers.as_view()),
    path('api/users/<int:pk>/', UserAccessDetail.as_view()),
    path('api/admin/users/', UserAccessList.as_view()),
    path('api/admin/users/<int:pk>/history/', UserAccessHistory.as_view()),
    path('api/admin/invitations/', InvitationList.as_view()),
    path('api/admin/invitations/<uuid:pk>/revoke/', InvitationRevoke.as_view()),
    path('api/admin/workbook-names/', name_links.WorkbookNames.as_view()),
    path('api/admin/workbook-names/link/', name_links.WorkbookNameLinkView.as_view()),
    path('api/admin/workbook-names/unlink/', name_links.WorkbookNameUnlink.as_view()),
    path('api/invitations/prepare/', prepare_invitation),
    path('api/dashboard/', dashboard.Dashboard.as_view()),
    path('api/search/', crm.GlobalSearch.as_view()),
    path('api/deletions/', deletion.DeletionList.as_view()),
    path('api/deletions/preview/', deletion.DeletionPreview.as_view()),
    path('api/deletions/<uuid:pk>/restore/', deletion.DeletionRestore.as_view()),
    path('api/opportunities/', opportunities.OpportunityList.as_view()),
    path('api/opportunities/<uuid:pk>/', opportunities.OpportunityDetail.as_view()),
    path('api/opportunities/<uuid:pk>/history/', opportunities.OpportunityHistory.as_view()),
    path('api/calendar/', calendar.Calendar.as_view()),
    path('api/activities/', crm.ActivityFeed.as_view()),
    path('api/activities/<uuid:pk>/', crm.ActivityDetail.as_view()),
    path('api/options/', dashboard.OrganizationOptions.as_view()),
    path('api/export/', exporting.ExportWorkbook.as_view()),
    path('api/export/backup/', exporting.ExportBackup.as_view()),
    path('api/attachments/', reporting.AttachmentUpload.as_view()),
    path('api/attachments/<uuid:pk>/', reporting.AttachmentDownload.as_view()),
    path('api/organizations/<uuid:pk>/contact-options/', features.ContactOptions.as_view()),
    path('api/organizations/<uuid:pk>/sources/', features.SourceReferences.as_view()),
    path('api/stages/', features.StageList.as_view()),
    path('api/contacts/', features.ContactList.as_view()),
    path('api/contacts/<uuid:pk>/', features.ContactDetail.as_view()),
    path('api/actions/', features.NextActionList.as_view()),
    path('api/actions/<uuid:pk>/', features.NextActionDetail.as_view()),
    path('api/saved-views/', features.SavedViewList.as_view()),
    path('api/saved-views/<int:pk>/', features.SavedViewDetail.as_view()),
    path('api/reports/', features.Reports.as_view()),
    path('api/imports/inspect/', importing.ImportInspect.as_view()),
    path('api/imports/upload/', import_upload.ImportUpload.as_view()),
    path('api/workbook-imports/inspect/', workbook_import.WorkbookInspect.as_view()),
    path('api/workbook-imports/<uuid:pk>/', workbook_import.WorkbookDetail.as_view()),
    path('api/workbook-imports/<uuid:pk>/preview/', workbook_import.WorkbookPreview.as_view()),
    path('api/workbook-imports/<uuid:pk>/commit/', workbook_import.WorkbookCommit.as_view()),
    path('api/imports/<uuid:pk>/', importing.ImportDetail.as_view()),
    path('api/imports/<uuid:pk>/preview/', importing.ImportPreview.as_view()),
    path('api/imports/<uuid:pk>/commit/', importing.ImportCommit.as_view()),
    path('api/intake/', intake.IntakeList.as_view()),
    path('api/intake/<uuid:pk>/', intake.IntakeDetail.as_view()),
    path('api/organizations/<uuid:pk>/stage-history/', features.StageHistoryList.as_view()),
    path('api/organizations/', crm.OrganizationList.as_view()),
    path('api/organizations/<uuid:pk>/', crm.OrganizationDetail.as_view()),
    path('api/organizations/<uuid:pk>/activities/', crm.ActivityList.as_view()),
]
if settings.DEV_LOGIN_ENABLED and settings.APP_ENV == 'development':
    urlpatterns += [path('api/dev-login/', identity.dev_login)]
if settings.GOOGLE_CONFIGURED:
    # Only Google OAuth routes; no password login, public signup, or connect endpoints.
    from allauth.socialaccount.providers.google.views import oauth2_login, oauth2_callback
    urlpatterns += [path('accounts/google/login/', oauth2_login, name='google_login'), path('accounts/google/login/callback/', oauth2_callback, name='google_callback'), path('accounts/google/cancelled/', TemplateView.as_view(template_name='socialaccount/login_cancelled.html'), name='socialaccount_login_cancelled')]
else:
    urlpatterns += [re_path(r'^accounts/google/.*$', google_unavailable)]
