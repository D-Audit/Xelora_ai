import unittest

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import legal
import models  # noqa: F401 - registers the users table
from auth_billing_models import TermsAcceptance
from database import Base


class TermsAcceptanceTests(unittest.TestCase):
    def test_acceptance_is_recorded_once_per_version(self):
        engine = create_engine("sqlite://")
        Base.metadata.create_all(engine, tables=[TermsAcceptance.__table__])
        db = sessionmaker(bind=engine)()

        self.assertEqual([], legal.accepted_versions(user_id=1, db=db)["versions"])
        for _ in range(2):
            legal.accept(legal.AcceptRequest(version="2026-10-12"), user_id=1, db=db)

        self.assertEqual(["2026-10-12"], legal.accepted_versions(user_id=1, db=db)["versions"])
        self.assertEqual([], legal.accepted_versions(user_id=2, db=db)["versions"])


if __name__ == "__main__":
    unittest.main()
