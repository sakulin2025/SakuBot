from fastapi import Depends,Request

def register(app,authorize,runtime):
    auth=[Depends(authorize)]
    @app.get('/api/system-states',dependencies=auth)
    async def list_states():return {'items':runtime.states.list()}
    @app.post('/api/system-states',dependencies=auth)
    async def create(request:Request):
        from .manual import save
        return save(runtime.states,await request.json())
    @app.put('/api/system-states/{identifier}',dependencies=auth)
    async def edit(identifier:str,request:Request):
        from .manual import save
        return save(runtime.states,await request.json(),identifier)
    @app.delete('/api/system-states/{identifier}',dependencies=auth)
    async def delete(identifier:str):
        from .manual import delete as remove
        return remove(runtime.states,identifier)
    @app.patch('/api/system-states/{identifier}',dependencies=auth)
    async def update(identifier:str,request:Request):
        data=await request.json()
        return runtime.states.update(identifier,data['value'],by='console',expected_version=data.get('expected_version'))
