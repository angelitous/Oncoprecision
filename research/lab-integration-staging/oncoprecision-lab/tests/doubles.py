"""TEST DOUBLES. These are NOT scientific engines: they only record what the pipeline hands them."""
from oncoprecision_lab.experiments.manifest import ArtifactRecord
from oncoprecision_lab.foundation.hashing import sha256_text
from oncoprecision_lab.integration.ports import EngineResult


class EchoEngine:
    def __init__(self, name: str, version: str = "0.0.0-test-double") -> None:
        self.name, self.version, self.calls = name, version, []

    def run(self, request):
        self.calls.append(request)
        art = ArtifactRecord(name=f"{self.name}:{request.task.value}:{request.channel}", sha256=sha256_text(self.name + request.task.value),
                             kind="features", source_dataset_ids=(request.dataset_id,), produced_by=request.task)
        return EngineResult(task=request.task, engine_name=self.name, engine_version=self.version, artifacts=(art,),
                            summary={"n_images": len(request.images), "n_annotations": len(request.annotations)})
