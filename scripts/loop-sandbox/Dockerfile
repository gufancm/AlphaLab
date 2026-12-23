FROM python:3.11-slim
ENV OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
RUN pip install --no-cache-dir numpy==2.4.6 pandas==2.3.3
COPY runner.py /runner.py
USER 65534:65534
ENTRYPOINT ["python","-IB","/runner.py"]
