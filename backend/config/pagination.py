from rest_framework.pagination import PageNumberPagination


class Pagination(PageNumberPagination):
    """50 rows by default; long lists that load as you scroll may ask for up to 200 at a time."""
    page_size = 50
    page_size_query_param = 'page_size'
    max_page_size = 200
