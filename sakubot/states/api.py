from fastapi import Depends,Request

def register(app,authorize,runtime):
    auth=[Depends(authorize)]
    @app.get('/api/system-states',dependencies=auth)
    async def list_states():return {'items':runtime.states.list()}
    @app.patch('/api/system-states/{identifier}',dependencies=auth)
    async def update(identifier:str,request:Request):
        data=await request.json()
        return runtime.states.update(identifier,data['value'],by='console',expected_version=data.get('expected_version'))
