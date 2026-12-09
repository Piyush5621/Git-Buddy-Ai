from django.db import migrations
from django.db.models import Exists, OuterRef


def repair_finished_indexes(apps, schema_editor):
    db = schema_editor.connection.alias
    Repository = apps.get_model("reviews", "Repository")
    Job = apps.get_model("reviews", "IndexingJob")
    active_jobs = Job.objects.using(db).filter(repository_id=OuterRef("pk"), status__in=("queued", "running"))
    finished = Repository.objects.using(db).filter(indexing_status="building").filter(~Exists(active_jobs))
    for state in ("complete", "partial"):
        finished.filter(active_index__status=state).update(indexing_status=state)


class Migration(migrations.Migration):
    dependencies = [("reviews", "0013_required_review_status")]
    operations = [migrations.RunPython(repair_finished_indexes, migrations.RunPython.noop)]
