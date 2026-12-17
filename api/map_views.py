from django.shortcuts import render


def map_page(request):
    return render(request, "api/map.html")