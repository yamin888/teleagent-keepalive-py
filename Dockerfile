FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple \
    || pip install --no-cache-dir -r requirements.txt
COPY ta ./ta
COPY main.py .
EXPOSE 8591
VOLUME ["/app/data"]
CMD ["python", "-X", "utf8", "main.py", "run"]
