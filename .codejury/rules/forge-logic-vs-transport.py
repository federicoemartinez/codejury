import urllib.request
from urllib.request import urlopen


def a(req):
    # ruleid: forge-logic-vs-transport
    return urllib.request.urlopen(req, timeout=30)


def b(req):
    # ruleid: forge-logic-vs-transport
    return urlopen(req, timeout=30)
