from django.apps import AppConfig


class CrmConfig(AppConfig):
    name = 'crm'

    def ready(self):
        from django.contrib.auth.signals import user_logged_in
        from .name_links import auto_link_on_sign_in
        user_logged_in.connect(auto_link_on_sign_in, dispatch_uid='crm.auto_link_workbook_names')
        # Once per migrate run (sender=self), after every app's migrations: the migration job's permission step.
        from django.db.models.signals import post_migrate
        from .db_grants import finalize_grants
        post_migrate.connect(finalize_grants, sender=self, dispatch_uid='crm.finalize_grants')
