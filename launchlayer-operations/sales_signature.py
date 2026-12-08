"""LaunchLayer's approved default email signature, version R4.0.
No recipient data, private credentials or external lookups.
"""
from html import escape

TEXT = ("Regards,\nLaunchLayer\nAI that ships. Spend that drops.\n"
        "CLOUD | DEVOPS | FINOPS | AI AUTOMATION\n"
        "Website: https://launchlayer.in/\n"
        "LinkedIn: https://www.linkedin.com/company/launch-layer-services/\n"
        "Email: admin@launchlayer.in\n"
        "Book a consultation: https://calendly.com/launchlayer-techh/30min")
LOGO = "https://ci3.googleusercontent.com/mail-sig/AIorK4xHgeTBGCS0cwRggGlP8y8TzpmMsMrHfBpelW1i5oDezZB1pzcrjoeptiP6A2ES-XZrBiNlDVGnuLs-"
VERSION = "launchlayer-r4.0"
LINKS = (("Website","https://launchlayer.in/"),
         ("LinkedIn","https://www.linkedin.com/company/launch-layer-services/"),
         ("Email","mailto:admin@launchlayer.in"),
         ("Book a consultation","https://calendly.com/launchlayer-techh/30min"))

def append(body):
    if not isinstance(body,str) or not body.strip() or TEXT in body:
        raise ValueError("plain unsigned body required")
    return body.strip()+"\n\n"+TEXT

def render(body):
    if not isinstance(body,str) or not body.endswith("\n\n"+TEXT) or body.count(TEXT)!=1:
        raise ValueError("exact reviewed signature required")
    content=body[:-len(TEXT)-2]
    copy="".join("<p>"+escape(p).replace("\n","<br>")+"</p>" for p in content.split("\n\n"))
    tags="".join('<td style="padding:0 5px 0 0"><span style="display:inline-block;background:#10252d;color:#fff;font-size:11px;font-weight:bold;padding:7px 9px;border-radius:3px;white-space:nowrap">'+escape(t)+'</span></td>' for t in ("CLOUD","DEVOPS","FINOPS","AI AUTOMATION"))
    links=" | ".join('<a style="color:#075964;font-weight:bold;text-decoration:none" href="'+escape(url,quote=True)+'">'+label+'</a>' for label,url in LINKS)
    return ('<div style="font:14px Arial,sans-serif;color:#222">'+copy+
        '<table cellpadding="0" cellspacing="0" style="background:#f2f5f6;color:#162e35;max-width:400px">'
        '<tr><td style="padding:0 0 9px">Regards,</td></tr><tr><td><table cellpadding="0" cellspacing="0"><tr>'
        '<td style="padding-right:12px"><img alt="LaunchLayer" width="96" height="96" src="'+LOGO+'"></td>'
        '<td style="border-left:3px solid #bd781f;padding:2px 0 2px 12px"><strong style="font-size:25px;color:#10252d">LaunchLayer</strong><br>'
        '<strong style="font-size:13px;color:#925416">AI that ships. Spend that drops.</strong></td></tr></table></td></tr>'
        '<tr><td style="padding:12px 0 10px"><table cellpadding="0" cellspacing="0"><tr>'+tags+'</tr></table></td></tr>'
        '<tr><td style="border-top:1px solid #d9e4e5;padding-top:10px">'+links+'</td></tr></table></div>')
