FROM python:3.12-slim
WORKDIR /lab
COPY app.py .
USER 10001:10001
EXPOSE 8000
CMD ["python", "-u", "app.py"]
