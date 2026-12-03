
from flask import render_template
from flask_mail import Message
from extensions import mail


def send_notification(recipient, subject, body):
    if not recipient:
        return False

    message = Message(
        subject=subject,
        recipients=[recipient],
        body=body
    )

    mail.send(message)
    return True


def notify_request_status(item):
    send_notification(
        item.requester.email,
        f"Request Update: {item.reference_no}",
        f"""
Hello {item.requester.name},

Your request {item.reference_no} has been updated.

Request: {item.title}
Type: {item.request_type}
Status: {item.status}

Please log in to RequestHub to view the details.

RequestHub Administration
"""
    )
