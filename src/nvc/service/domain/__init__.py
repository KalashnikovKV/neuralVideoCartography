"""Business rules of the job service: no HTTP and no SQL here.

``access`` decides who is calling, ``pairing`` connects a computer to a phone, ``jobs`` adds
captures and serves their builds. They work through the repositories and report what went
wrong with the errors of ``errors``; the API turns those into HTTP answers.
"""
