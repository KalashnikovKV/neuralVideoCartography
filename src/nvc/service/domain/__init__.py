"""Business rules of the job service: no HTTP and no SQL here.

``access`` decides who is calling, ``pairing`` connects a computer to a phone, ``jobs`` adds
captures and serves their builds, ``builds`` decides how a build ends, ``retention`` what is
deleted and when. Their services (``AccessService``, ``PairingService``, ``JobService``) own
the units of work: the routes never open one. They work through the repositories and report
what went wrong with the errors of ``errors``; the API turns those into HTTP answers.
"""
