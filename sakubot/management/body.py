"""One input boundary for versioned and legacy handlers."""
from fastapi import Body, Depends, Request
from pydantic import BaseModel


def body_check(model, optional=False):
    async def validate(request: Request, body: model = Body(None if optional else ...)):
        # PATCH and blank-secret semantics depend on presence, including nested fields.
        request.state.validated_body = (
            body.model_dump(exclude_unset=True) if isinstance(body, BaseModel) else body
        )
    return Depends(validate)


async def read_body(request: Request):
    if hasattr(request.state, 'validated_body'):
        return request.state.validated_body
    return await request.json()  # legacy clients retain the original parser
