from celery import Celery, Task

from app import create_app

flask_app = create_app()


class AppTask(Task):
    def __call__(self, *args, **kwargs):
        with flask_app.app_context():
            return self.run(*args, **kwargs)


celery = Celery("privacy", task_cls=AppTask)
celery.conf.update(
    broker_url=flask_app.config["REDIS_URL"],
    task_serializer="json",
    accept_content=["json"],
    task_ignore_result=True,
    worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    broker_connection_timeout=3,
    broker_transport_options={
        "socket_connect_timeout": 3,
        "socket_timeout": 3,
        "visibility_timeout": 300,
    },
)


@celery.task(name="privacy.process")
def process_job(job_id):
    from app.jobs import process

    process(job_id)
