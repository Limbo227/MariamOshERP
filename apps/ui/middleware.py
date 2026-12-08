from django.utils.cache import patch_vary_headers


class EmbeddedMiddleware:
    """Marks a page opened inside a workplace tab (an iframe of this site).

    Such a page is drawn without the sidebar and the top bar: the workplace around it has them.
    The browser says where the page goes in Sec-Fetch-Dest. static/js/embedded.js covers browsers
    that do not send it. The same address gives two different pages, so the answer varies on it.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.embedded = request.headers.get("Sec-Fetch-Dest") == "iframe"
        response = self.get_response(request)
        if response.get("Content-Type", "").startswith("text/html"):
            patch_vary_headers(response, ["Sec-Fetch-Dest"])
        return response
