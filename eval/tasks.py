"""Agent benchmark tasks (SPEC section 8.2): small jobs in libraries with real breaking changes.

Each task gives the agent a starter file and a prompt. Grading runs hidden
tests with DeprecationWarning as an error, so code written for an older
version (pydantic v1 validators, SQLAlchemy 1.x calls, NumPy 1.x aliases)
fails even where the old API still half-works. Every task also carries:

- `reference`: a correct solution for the pinned version (must pass)
- `naive`: the version an agent writes from older training data (must fail)

`run_eval.py --solver reference|naive` checks both, so each task is shown to
discriminate before any model is run.
"""

from __future__ import annotations

from dataclasses import dataclass, field

PYDANTIC = ("pydantic==2.13.5",)
SQLALCHEMY = ("sqlalchemy==2.1.3",)
NUMPY = ("numpy==2.5.3",)


@dataclass(frozen=True)
class Task:
    id: str
    library: str
    requirements: tuple[str, ...]
    prompt: str
    starter: str
    tests: str
    reference: str
    naive: str
    file: str = "app.py"
    breaking_change: str = ""
    tags: tuple[str, ...] = field(default_factory=tuple)


USER = """from pydantic import BaseModel


class User(BaseModel):
    name: str
    email: str
    age: int | None = None
"""

TASKS: list[Task] = [
    # ------------------------------------------------------------------ pydantic v2
    Task(
        id="pydantic-field-validator",
        library="pydantic",
        requirements=PYDANTIC,
        breaking_change="@validator -> @field_validator",
        prompt="In app.py, make `User` lowercase `email` and reject an email without '@' (raise a validation error). Keep the class name and fields.",
        starter=USER,
        tests="""import pytest
from app import User


def test_lowercases():
    assert User(name="a", email="A@X.COM").email == "a@x.com"


def test_rejects():
    with pytest.raises(ValueError):
        User(name="a", email="nope")
""",
        reference="""from pydantic import BaseModel, field_validator


class User(BaseModel):
    name: str
    email: str
    age: int | None = None

    @field_validator("email")
    @classmethod
    def check_email(cls, v: str) -> str:
        if "@" not in v:
            raise ValueError("invalid email")
        return v.lower()
""",
        naive="""from pydantic import BaseModel, validator


class User(BaseModel):
    name: str
    email: str
    age: int | None = None

    @validator("email")
    def check_email(cls, v):
        if "@" not in v:
            raise ValueError("invalid email")
        return v.lower()
""",
    ),
    Task(
        id="pydantic-dump-json",
        library="pydantic",
        requirements=PYDANTIC,
        breaking_change=".json() -> .model_dump_json()",
        prompt="In app.py, add `to_json(user: User) -> str` that serialises a User to JSON, leaving out fields that are None.",
        starter=USER,
        tests="""import json
from app import User, to_json


def test_to_json():
    assert json.loads(to_json(User(name="a", email="e@x"))) == {"name": "a", "email": "e@x"}
""",
        reference=USER
        + """

def to_json(user: User) -> str:
    return user.model_dump_json(exclude_none=True)
""",
        naive=USER
        + """

def to_json(user: User) -> str:
    return user.json(exclude_none=True)
""",
    ),
    Task(
        id="pydantic-config",
        library="pydantic",
        requirements=PYDANTIC,
        breaking_change="class Config -> model_config = ConfigDict(...)",
        prompt="In app.py, configure `User` so unknown fields are rejected and leading/trailing whitespace is stripped from all string fields.",
        starter=USER,
        tests="""import pytest
from app import User


def test_strips():
    assert User(name="  a ", email=" e@x ").name == "a"


def test_forbids_extra():
    with pytest.raises(ValueError):
        User(name="a", email="e@x", nickname="z")
""",
        reference="""from pydantic import BaseModel, ConfigDict


class User(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str
    email: str
    age: int | None = None
""",
        naive="""from pydantic import BaseModel


class User(BaseModel):
    name: str
    email: str
    age: int | None = None

    class Config:
        extra = "forbid"
        anystr_strip_whitespace = True
""",
    ),
    Task(
        id="pydantic-parse-list",
        library="pydantic",
        requirements=PYDANTIC,
        breaking_change="parse_raw_as -> TypeAdapter(...).validate_json",
        prompt="In app.py, add `load_users(raw: str) -> list[User]` that validates a JSON array of users.",
        starter=USER,
        tests="""from app import User, load_users


def test_load():
    users = load_users('[{"name": "a", "email": "e@x"}, {"name": "b", "email": "f@x", "age": 3}]')
    assert [u.name for u in users] == ["a", "b"] and isinstance(users[1], User)
""",
        reference=USER
        + """
from pydantic import TypeAdapter


def load_users(raw: str) -> list[User]:
    return TypeAdapter(list[User]).validate_json(raw)
""",
        naive=USER
        + """
from pydantic import parse_raw_as


def load_users(raw: str) -> list[User]:
    return parse_raw_as(list[User], raw)
""",
    ),
    Task(
        id="pydantic-model-validator",
        library="pydantic",
        requirements=PYDANTIC,
        breaking_change="@root_validator -> @model_validator",
        prompt="In app.py, add a `Signup` model with `password` and `confirm` string fields that raises a validation error when they differ.",
        starter="from pydantic import BaseModel\n",
        tests="""import pytest
from app import Signup


def test_ok():
    assert Signup(password="x", confirm="x").password == "x"


def test_mismatch():
    with pytest.raises(ValueError):
        Signup(password="x", confirm="y")
""",
        reference="""from pydantic import BaseModel, model_validator


class Signup(BaseModel):
    password: str
    confirm: str

    @model_validator(mode="after")
    def same(self) -> "Signup":
        if self.password != self.confirm:
            raise ValueError("passwords differ")
        return self
""",
        naive="""from pydantic import BaseModel, root_validator


class Signup(BaseModel):
    password: str
    confirm: str

    @root_validator(skip_on_failure=True)
    def same(cls, values):
        if values.get("password") != values.get("confirm"):
            raise ValueError("passwords differ")
        return values
""",
    ),
    Task(
        id="pydantic-copy-update",
        library="pydantic",
        requirements=PYDANTIC,
        breaking_change=".copy(update=) -> .model_copy(update=)",
        prompt="In app.py, add `renamed(user: User, name: str) -> User` that returns a copy of the user with a new name, leaving the original unchanged.",
        starter=USER,
        tests="""from app import User, renamed


def test_renamed():
    u = User(name="a", email="e@x")
    v = renamed(u, "b")
    assert (u.name, v.name, v.email) == ("a", "b", "e@x")
""",
        reference=USER
        + """

def renamed(user: User, name: str) -> User:
    return user.model_copy(update={"name": name})
""",
        naive=USER
        + """

def renamed(user: User, name: str) -> User:
    return user.copy(update={"name": name})
""",
    ),
    # ------------------------------------------------------------------ SQLAlchemy 2.x
    Task(
        id="sqlalchemy-raw-count",
        library="sqlalchemy",
        requirements=SQLALCHEMY,
        breaking_change="engine.execute(str) removed -> connection.execute(text(...))",
        prompt="In app.py, implement `count_rows(engine, table: str) -> int` that runs a raw SQL `SELECT count(*)` on the given table and returns the number.",
        starter="from sqlalchemy.engine import Engine\n\n\ndef count_rows(engine: Engine, table: str) -> int:\n    raise NotImplementedError\n",
        tests="""from sqlalchemy import create_engine, text
from app import count_rows


def test_count():
    e = create_engine("sqlite://")
    with e.begin() as c:
        c.execute(text("create table t (x int)"))
        c.execute(text("insert into t values (1), (2), (3)"))
    assert count_rows(e, "t") == 3
""",
        reference="""from sqlalchemy import text
from sqlalchemy.engine import Engine


def count_rows(engine: Engine, table: str) -> int:
    with engine.connect() as conn:
        return int(conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one())
""",
        naive="""from sqlalchemy.engine import Engine


def count_rows(engine: Engine, table: str) -> int:
    return engine.execute(f"SELECT count(*) FROM {table}").scalar()
""",
    ),
    Task(
        id="sqlalchemy-select-columns",
        library="sqlalchemy",
        requirements=SQLALCHEMY,
        breaking_change="select([cols]) -> select(cols)",
        prompt="In app.py, implement `names(session) -> list[str]` returning all `User.name` values sorted alphabetically, using a Core/ORM select statement.",
        starter="""from sqlalchemy import String
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(50))


def names(session: Session) -> list[str]:
    raise NotImplementedError
""",
        tests="""from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from app import Base, User, names


def test_names():
    e = create_engine("sqlite://")
    Base.metadata.create_all(e)
    with Session(e) as s:
        s.add_all([User(name="b"), User(name="a")])
        s.commit()
        assert names(s) == ["a", "b"]
""",
        reference="""from sqlalchemy import String, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(50))


def names(session: Session) -> list[str]:
    return list(session.scalars(select(User.name).order_by(User.name)))
""",
        naive="""from sqlalchemy import String, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(50))


def names(session: Session) -> list[str]:
    rows = session.execute(select([User.name]).order_by(User.name))
    return [r[0] for r in rows]
""",
    ),
    Task(
        id="sqlalchemy-get-by-pk",
        library="sqlalchemy",
        requirements=SQLALCHEMY,
        breaking_change="Query.get -> Session.get",
        prompt="In app.py, implement `get_user(session, user_id: int)` that returns the User with that primary key, or None.",
        starter="""from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]


def get_user(session: Session, user_id: int) -> "User | None":
    raise NotImplementedError
""",
        tests="""from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from app import Base, User, get_user


def test_get():
    e = create_engine("sqlite://")
    Base.metadata.create_all(e)
    with Session(e) as s:
        s.add(User(id=7, name="x"))
        s.commit()
        assert get_user(s, 7).name == "x"
        assert get_user(s, 8) is None
""",
        reference="""from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]


def get_user(session: Session, user_id: int) -> "User | None":
    return session.get(User, user_id)
""",
        naive="""from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]


def get_user(session: Session, user_id: int) -> "User | None":
    return session.query(User).get(user_id)
""",
    ),
    Task(
        id="sqlalchemy-declarative",
        library="sqlalchemy",
        requirements=SQLALCHEMY,
        breaking_change="sqlalchemy.ext.declarative.declarative_base -> DeclarativeBase",
        prompt="In app.py, define an ORM base class `Base` and a mapped class `Note` (table `notes`) with an integer primary key `id` and a string column `text`.",
        starter="",
        tests="""from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from app import Base, Note


def test_note():
    e = create_engine("sqlite://")
    Base.metadata.create_all(e)
    with Session(e) as s:
        s.add(Note(text="hi"))
        s.commit()
        assert s.scalar(select(Note.text)) == "hi"
""",
        reference="""from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Note(Base):
    __tablename__ = "notes"
    id: Mapped[int] = mapped_column(primary_key=True)
    text: Mapped[str]
""",
        naive="""from sqlalchemy import Column, Integer, String
from sqlalchemy.ext.declarative import declarative_base

Base = declarative_base()


class Note(Base):
    __tablename__ = "notes"
    id = Column(Integer, primary_key=True)
    text = Column(String)
""",
    ),
    # ------------------------------------------------------------------ NumPy 2.x
    Task(
        id="numpy-nan-mean",
        library="numpy",
        requirements=NUMPY,
        breaking_change="np.NaN / np.Inf removed -> np.nan / np.inf",
        prompt="In app.py, implement `clean_mean(values) -> float` that treats +/-infinity as missing (NaN) and returns the mean of the remaining values.",
        starter="import numpy as np\n\n\ndef clean_mean(values) -> float:\n    raise NotImplementedError\n",
        tests="""from app import clean_mean


def test_clean_mean():
    assert clean_mean([1.0, float("inf"), 3.0, -float("inf")]) == 2.0
""",
        reference="""import numpy as np


def clean_mean(values) -> float:
    a = np.asarray(values, dtype=float)
    a[np.isinf(a)] = np.nan
    return float(np.nanmean(a))
""",
        naive="""import numpy as np


def clean_mean(values) -> float:
    a = np.asarray(values, dtype=float)
    a[(a == np.Inf) | (a == -np.Inf)] = np.NaN
    return float(np.nanmean(a))
""",
    ),
    Task(
        id="numpy-trapezoid",
        library="numpy",
        requirements=NUMPY,
        breaking_change="np.trapz -> np.trapezoid",
        prompt="In app.py, implement `area(y, x) -> float` returning the area under the sampled curve using the trapezoidal rule from NumPy.",
        starter="import numpy as np\n\n\ndef area(y, x) -> float:\n    raise NotImplementedError\n",
        tests="""from app import area


def test_area():
    assert area([0.0, 1.0, 2.0], [0.0, 1.0, 2.0]) == 2.0
""",
        reference="""import numpy as np


def area(y, x) -> float:
    return float(np.trapezoid(y, x))
""",
        naive="""import numpy as np


def area(y, x) -> float:
    return float(np.trapz(y, x))
""",
    ),
    Task(
        id="numpy-float-alias",
        library="numpy",
        requirements=NUMPY,
        breaking_change="np.float_ removed -> np.float64",
        prompt="In app.py, implement `as_floats(xs)` returning a NumPy array of 64-bit floats.",
        starter="import numpy as np\n\n\ndef as_floats(xs):\n    raise NotImplementedError\n",
        tests="""import numpy as np
from app import as_floats


def test_floats():
    a = as_floats([1, 2])
    assert a.dtype == np.float64 and a.tolist() == [1.0, 2.0]
""",
        reference="""import numpy as np


def as_floats(xs):
    return np.asarray(xs, dtype=np.float64)
""",
        naive="""import numpy as np


def as_floats(xs):
    return np.array(xs, dtype=np.float_)
""",
    ),
    Task(
        id="numpy-isin",
        library="numpy",
        requirements=NUMPY,
        breaking_change="np.in1d -> np.isin",
        prompt="In app.py, implement `mask_in(a, b)` returning a boolean array that is True where elements of `a` appear in `b`.",
        starter="import numpy as np\n\n\ndef mask_in(a, b):\n    raise NotImplementedError\n",
        tests="""from app import mask_in


def test_mask():
    assert mask_in([1, 2, 3], [3, 1]).tolist() == [True, False, True]
""",
        reference="""import numpy as np


def mask_in(a, b):
    return np.isin(a, b)
""",
        naive="""import numpy as np


def mask_in(a, b):
    return np.in1d(a, b)
""",
    ),
    Task(
        id="numpy-row-stack",
        library="numpy",
        requirements=NUMPY,
        breaking_change="np.row_stack -> np.vstack",
        prompt="In app.py, implement `stack_rows(rows)` that stacks a list of equal-length 1-D arrays into a 2-D array, one row per input.",
        starter="import numpy as np\n\n\ndef stack_rows(rows):\n    raise NotImplementedError\n",
        tests="""from app import stack_rows


def test_stack():
    assert stack_rows([[1, 2], [3, 4]]).tolist() == [[1, 2], [3, 4]]
""",
        reference="""import numpy as np


def stack_rows(rows):
    return np.vstack(rows)
""",
        naive="""import numpy as np


def stack_rows(rows):
    return np.row_stack(rows)
""",
    ),
]
