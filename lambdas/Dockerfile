# One image for the whole pipeline. infra/aws/template.yaml picks each
# function's handler with ImageConfig.Command.
FROM public.ecr.aws/lambda/python:3.12
COPY requirements.txt ${LAMBDA_TASK_ROOT}/
RUN pip install --no-cache-dir -r requirements.txt
COPY handlers ${LAMBDA_TASK_ROOT}/handlers
CMD ["handlers.classify.handler"]
