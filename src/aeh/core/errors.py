"""Every AEH failure derives from AEHError, so callers can catch one type and still read context."""


class AEHError(Exception):
    code = "AEH_ERROR"

    def __init__(self, message: str, **context):
        super().__init__(message)
        self.context = context      # extra facts for logs, e.g. task_id=..., path=...


class ConfigError(AEHError): code = "CONFIG"
class SchemaError(AEHError): code = "SCHEMA"
class TaskError(AEHError): code = "TASK"
class SandboxError(AEHError): code = "SANDBOX"
class ArchitectureError(AEHError): code = "ARCH"
class RegistryError(AEHError): code = "REGISTRY"
class ScenarioError(AEHError): code = "SCENARIO"
class TraceError(AEHError): code = "TRACE"
class DetectorError(AEHError): code = "DETECTOR"
class ReplayError(AEHError): code = "REPLAY"
class RunError(AEHError): code = "RUN"
class RunLockedError(RunError): code = "RUN_LOCKED"
class OrphanRunDirectoryError(RunError): code = "RUN_ORPHAN"
