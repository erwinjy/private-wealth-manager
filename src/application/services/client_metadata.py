"""Read-only application versus infrastructure identity projection."""
class ClientMetadataService:
    def __init__(self, db, manifest):
        self.db=db
        self.manifest=dict(manifest)

    def version(self):
        result=dict(self.manifest)
        result['infrastructure_revision']=self.db.readiness().get('infrastructure_revision','UNKNOWN')
        return result
