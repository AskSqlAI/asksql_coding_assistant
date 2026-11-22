class Tool:
    @property
    def full_description(self):
        return {"name":self.name,"description":self.description,"arguments":self.args}

    async def execute(self, **kwargs):
        raise NotImplementedError
