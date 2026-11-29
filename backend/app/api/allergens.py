from datetime import date

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import timeutil
from ..audit import audit
from ..db import get_db
from ..deps import require
from ..models import Dish, User
from ..services import documents as svc
from ..services.inventory import norm
from ..services.reference import user_names
from ..services.settings import get_setting

router = APIRouter(prefix="/api/allergens", tags=["allergens"])
KEYS = {k for k, _ in svc.ALLERGENS}


class DishIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    category: str = Field(default="", max_length=60)
    ingredients: str = Field(default="", max_length=2000)
    allergens: dict[str, str] = Field(default_factory=dict)

    @field_validator("allergens")
    @classmethod
    def _known(cls, value: dict[str, str] | None) -> dict[str, str] | None:
        if value is not None and any(k not in KEYS or v not in svc.LEVELS for k, v in value.items()):
            raise ValueError("Unknown allergen or level")
        return value


class DishUpdate(DishIn):
    name: str | None = Field(default=None, min_length=2, max_length=120)  # type: ignore[assignment]
    category: str | None = Field(default=None, max_length=60)  # type: ignore[assignment]
    ingredients: str | None = Field(default=None, max_length=2000)  # type: ignore[assignment]
    allergens: dict[str, str] | None = None  # type: ignore[assignment]
    active: bool | None = None


def _shown(d: Dish, who: dict[int, str], today: date, review_days: int) -> dict:
    return {"id": d.id, "name": d.name, "category": d.category, "ingredients": d.ingredients, "allergens": d.allergens, "active": d.active,
            "reviewed_on": d.reviewed_on.isoformat() if d.reviewed_on else None, "reviewed_by": who.get(d.reviewed_by, "") if d.reviewed_by else "",
            "review_due": d.reviewed_on is None or (today - d.reviewed_on).days > review_days}


@router.get("")
def matrix(user: User = Depends(require("checklist.view")), db: Session = Depends(get_db)):
    who, today, days = user_names(db), timeutil.utc_now().date(), get_setting(db, "allergen.review_days")
    dishes = [_shown(d, who, today, days) for d in db.scalars(select(Dish).order_by(Dish.active.desc(), Dish.category, Dish.name))]
    return {"allergens": [{"key": k, "label": label} for k, label in svc.ALLERGENS], "dishes": dishes, "review_days": days}


@router.post("", status_code=201)
def add_dish(body: DishIn, user: User = Depends(require("temp.review")), db: Session = Depends(get_db)):
    key = norm(body.name)
    if db.scalar(select(Dish.id).where(Dish.name_key == key)):
        raise HTTPException(status.HTTP_409_CONFLICT, "A dish with that name already exists")
    dish = Dish(name=" ".join(body.name.split()), name_key=key, category=body.category.strip(), ingredients=body.ingredients.strip(), allergens=body.allergens,
                reviewed_on=timeutil.utc_now().date(), reviewed_by=user.id, updated_at=timeutil.utc_now())
    db.add(dish)
    db.flush()
    audit(db, user, "allergen.add", "dish", dish.id, None, {"name": dish.name, "allergens": dish.allergens})
    db.commit()
    return _shown(dish, user_names(db), timeutil.utc_now().date(), get_setting(db, "allergen.review_days"))


@router.put("/{dish_id}")
def update_dish(dish_id: int, body: DishUpdate, user: User = Depends(require("temp.review")), db: Session = Depends(get_db)):
    """Any change to a dish's allergens counts as a review by the person who made it."""
    dish = db.get(Dish, dish_id)
    if not dish:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Dish not found")
    changes = body.model_dump(exclude_unset=True)
    before = {"allergens": dish.allergens, "name": dish.name}
    if "name" in changes and changes["name"]:
        key = norm(changes["name"])
        if db.scalar(select(Dish.id).where(Dish.name_key == key, Dish.id != dish.id)):
            raise HTTPException(status.HTTP_409_CONFLICT, "A dish with that name already exists")
        dish.name, dish.name_key = " ".join(changes["name"].split()), key
    for field in ("category", "ingredients"):
        if changes.get(field) is not None:
            setattr(dish, field, changes[field].strip())
    if changes.get("allergens") is not None:
        dish.allergens = changes["allergens"]
    if "active" in changes and changes["active"] is not None:
        dish.active = changes["active"]
    dish.reviewed_on, dish.reviewed_by, dish.updated_at = timeutil.utc_now().date(), user.id, timeutil.utc_now()
    audit(db, user, "allergen.update", "dish", dish.id, before, {"allergens": dish.allergens, "name": dish.name, "active": dish.active})
    db.commit()
    return _shown(dish, user_names(db), timeutil.utc_now().date(), get_setting(db, "allergen.review_days"))


@router.post("/{dish_id}/review")
def confirm(dish_id: int, user: User = Depends(require("temp.review")), db: Session = Depends(get_db)):
    """The recipe was checked and the allergens are still right."""
    dish = db.get(Dish, dish_id)
    if not dish:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Dish not found")
    dish.reviewed_on, dish.reviewed_by = timeutil.utc_now().date(), user.id
    audit(db, user, "allergen.review", "dish", dish.id, None, None)
    db.commit()
    return _shown(dish, user_names(db), timeutil.utc_now().date(), get_setting(db, "allergen.review_days"))
