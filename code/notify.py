#!/usr/bin/env python3
import smtplib, sys
from email.mime.text import MIMEText

PW = open("/home/franco_sirena/streamnico/.gmail_pass").read().strip()

def send(subject, body):
    msg = MIMEText(body)
    msg["Subject"] = subject
    msg["From"] = "<REDACTED_EMAIL>"
    msg["To"] = "<REDACTED_EMAIL>"
    s = smtplib.SMTP("smtp.gmail.com", 587, timeout=30)
    s.starttls()
    s.login("<REDACTED_EMAIL>", PW)
    s.send_message(msg)
    s.quit()

if __name__ == "__main__":
    send(sys.argv[1], sys.argv[2])
