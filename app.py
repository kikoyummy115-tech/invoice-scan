
import os
import json
import base64
import uuid
from io import BytesIO
from datetime import datetime

import pandas as pd
from dotenv import load_dotenv
from flask import (
    Flask, render_template, request,
    redirect, url_for, flash, send_file, session
)
from flask_sqlalchemy import SQLAlchemy
from flask_migrate import Migrate
from sqlalchemy import Numeric
from openai import OpenAI


load_dotenv()

app = Flask(__name__)

app.config["SECRET_KEY"] = os.getenv("SECRET_KEY")

database_url = os.getenv("DATABASE_URL")

if not app.config["SECRET_KEY"]:
    raise RuntimeError("SECRET_KEY is missing from .env")

if not database_url:
    raise RuntimeError("DATABASE_URL is missing from .env")

# Support standard Neon PostgreSQL URLs.
if database_url.startswith("postgres://"):
    database_url = database_url.replace(
        "postgres://", "postgresql+psycopg://", 1
    )
elif database_url.startswith("postgresql://"):
    database_url = database_url.replace(
        "postgresql://", "postgresql+psycopg://", 1
    )

app.config["SQLALCHEMY_DATABASE_URI"] = database_url
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {
    "pool_pre_ping": True,
    "pool_recycle": 300,
}

app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024

db = SQLAlchemy(app)
migrate = Migrate(app=app, db=db)

client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

MODEL = os.getenv("OPENAI_MODEL")

CATEGORIES = [
    "Food",
    "Transport",
    "Shopping",
    "Office",
    "Utilities",
    "Travel",
    "Healthcare",
    "Other"
]

ALLOWED_EXTENSIONS = {"jpg", "jpeg", "png", "webp"}


# --------------------------------
# 1. DATABASE MODELS
# --------------------------------


class Expense(db.Model):
    __tablename__ = "expenses"

    id = db.Column(db.Integer, primary_key=True)

    merchant = db.Column(db.String(150), nullable=False)
    expense_date = db.Column(db.Date, nullable=False)
    amount = db.Column(db.Numeric(14, 2), nullable=False)
    currency = db.Column(db.String(10), nullable=False)
    category = db.Column(db.String(50), nullable=False)

    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        nullable=False
    )

    # One receipt can contain multiple items
    items = db.relationship(
        "ExpenseItem",
        back_populates="expense",
        cascade="all, delete-orphan"
    )


class ExpenseItem(db.Model):
    __tablename__ = "expense_items"

    id = db.Column(db.Integer, primary_key=True)

    expense_id = db.Column(
        db.Integer,
        db.ForeignKey("expenses.id"),
        nullable=False
    )
    product_name = db.Column(db.String(150), nullable=False)
    quantity = db.Column(db.Numeric(12, 3), nullable=False)
    unit = db.Column(db.String(30), nullable=False)
    unit_price = db.Column(db.Numeric(14, 2), nullable=False)
    total_price = db.Column(db.Numeric(14, 2), nullable=False)

    expense = db.relationship(
        "Expense",
        back_populates="items"
    )


class PendingExpense(db.Model):
    __tablename__ = "pending_expenses"

    id = db.Column(db.Integer, primary_key=True)
    token = db.Column(
        db.String(36),
        unique=True,
        nullable=False,
        index=True
    )
    merchant = db.Column(db.String(150))
    expense_date = db.Column(db.Date)
    amount = db.Column(Numeric(14, 2))
    currency = db.Column(db.String(10))
    category = db.Column(db.String(50))
    items_json = db.Column(db.JSON, nullable=True)
    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        nullable=False
    )


# --------------------------------
# 2. FILE VALIDATION
# --------------------------------

def allowed_file(filename):
    if "." not in filename:
        return False

    extension = filename.rsplit(".", 1)[1].lower()
    return extension in ALLOWED_EXTENSIONS


# --------------------------------
# 3. AI RECEIPT EXTRACTION
# --------------------------------

def extract_receipt(image_bytes, extension):

    mime_types = {
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "png": "image/png",
        "webp": "image/webp"
    }

    mime_type = mime_types[extension]
    encoded_image = base64.b64encode(
        image_bytes
    ).decode("utf-8")

    image_data = (
        f"data:{mime_type};base64,{encoded_image}"
    )
    
    prompt = """
    Extract receipt information.

    Return JSON:

    {
        "merchant": "Shop name",
        "date": "2026-12-19",
        "amount": 8.00,
        "currency": "USD",
        "category": "Food",

        "items": [
            {
                "product_name": "Coffee",
                "quantity": 2,
                "unit": "cup",
                "unit_price": 2.50,
                "total_price": 5.00
            },
            {
                "product_name": "Bread",
                "quantity": 3,
                "unit": "piece",
                "unit_price": 1.00,
                "total_price": 3.00
            }
        ]
    }

    Rules:
    - Extract individual receipt line items.
    - Do not treat subtotal as final amount.
    - Do not invent missing quantities.
    - Use null for unknown values.
    - Return valid JSON only.
    """
    
    response = client.responses.create(
        model=MODEL,
        input=[
            {
                "role": "user",
                "content": [
                    {
                        "type": "input_text",
                        "text": prompt
                    },
                    {
                        "type": "input_image",
                        "image_url": image_data
                    }
                ]
            }
        ],
        text={
            "format": {
                "type": "json_object"
            }
        }
    )

    return json.loads(response.output_text)


# --------------------------------
# 4. DASHBOARD
# --------------------------------

@app.route("/")
def index():

    expenses = Expense.query.order_by(
        Expense.id.desc()
    ).all()

    total = db.session.query(
        db.func.sum(Expense.amount)
    ).scalar() or 0

    count = Expense.query.count()

    return render_template(
        "index.html",
        expenses=expenses,
        total=total,
        count=count
    )


# --------------------------------
# 5. UPLOAD RECEIPT
# --------------------------------

@app.route("/upload", methods=["POST"])
def upload():

    file = request.files.get("receipt")

    if not file or file.filename == "":
        flash("Please select a receipt image.", "error")
        return redirect(url_for("index"))

    if not allowed_file(file.filename):
        flash("Unsupported image format.", "error")
        return redirect(url_for("index"))

    extension = file.filename.rsplit(".", 1)[1].lower()

    try:

        image_bytes = file.read()

        if not image_bytes:
            raise ValueError("Empty image.")

        extracted = extract_receipt(
            image_bytes,
            extension
        )

        merchant = extracted.get("merchant")
        date_value = extracted.get("date")
        amount_value = extracted.get("amount")
        currency = extracted.get("currency")
        category = extracted.get("category")

        # Validate extracted date.
        expense_date = None

        if date_value:
            expense_date = datetime.strptime(
                date_value, "%Y-%m-%d"
            ).date()

        # Validate extracted amount.
        amount = None

        if amount_value is not None:
            amount = float(amount_value)

            if amount <= 0:
                raise ValueError("Invalid amount.")

        if category not in CATEGORIES:
            category = "Other"

        # Create a pending record for user review.
        token = str(uuid.uuid4())

        pending = PendingExpense(
            token=token,
            merchant=merchant,
            expense_date=expense_date,
            amount=amount,
            currency=currency or "USD",
            category=category,
            items_json=extracted.get("items", [])
        )

        db.session.add(pending)
        db.session.commit()

        session["pending_token"] = token

        return redirect(url_for("review"))

    except Exception:

        db.session.rollback()

        app.logger.exception("Receipt extraction failed")

        flash(
            "Could not extract this receipt. Check the image and try again.",
            "error"
        )

        return redirect(url_for("index"))


# --------------------------------
# 6. REVIEW AND SAVE EXPENSE
# --------------------------------

@app.route("/review", methods=["GET", "POST"])
def review():

    token = session.get("pending_token")

    if not token:
        flash("No receipt is waiting for review.", "error")
        return redirect(url_for("index"))

    pending = PendingExpense.query.filter_by(
        token=token
    ).first()

    if not pending:
        session.pop("pending_token", None)
        flash("Pending receipt not found.", "error")
        return redirect(url_for("index"))

    if request.method == "POST":

        try:

            merchant = request.form.get(
                "merchant", ""
            ).strip()

            date_value = request.form.get(
                "expense_date", ""
            )

            amount = float(
                request.form.get("amount", "")
            )

            currency = request.form.get(
                "currency", ""
            ).strip().upper()

            category = request.form.get("category", "")

            if not merchant or not currency:
                raise ValueError("Merchant and currency are required.")

            if amount <= 0:
                raise ValueError("Amount must be positive.")

            if len(currency) > 10:
                raise ValueError("Currency code is too long.")

            if category not in CATEGORIES:
                raise ValueError("Invalid category.")

            expense_date = datetime.strptime(
                date_value, "%Y-%m-%d"
            ).date()

            expense = Expense(
                merchant=merchant,
                expense_date=expense_date,
                amount=amount,
                currency=currency,
                category=category
            )
            db.session.add(expense)
            db.session.flush()

            items = pending.items_json or []

            for item in items:
                # Get editable item values submitted from review.html
                product_names = request.form.getlist("product_name[]")
                quantities = request.form.getlist("quantity[]")
                units = request.form.getlist("unit[]")
                unit_prices = request.form.getlist("unit_price[]")

                # Make sure all item fields have matching lengths
                if not (
                    len(product_names)
                    == len(quantities)
                    == len(units)
                    == len(unit_prices)
                ):
                    raise ValueError("Invalid receipt item data.")

                # Save each item
                for name, qty, unit, price in zip(
                    product_names,
                    quantities,
                    units,
                    unit_prices
                ):
                    name = name.strip()
                    unit = unit.strip()

                    if not name or not unit:
                        raise ValueError("Product name and unit are required.")

                    quantity = float(qty)
                    unit_price = float(price)

                    if quantity <= 0 or unit_price < 0:
                        raise ValueError("Invalid quantity or unit price.")

                    total_price = round(quantity * unit_price, 2)

                    expense_item = ExpenseItem(
                        expense_id=expense.id,
                        product_name=name,
                        quantity=quantity,
                        unit=unit,
                        unit_price=unit_price,
                        total_price=total_price
                    )

                    db.session.add(expense_item)
            db.session.delete(pending)
            db.session.commit()

            session.pop("pending_token", None)

            flash("Expense saved successfully!", "success")

            return redirect(url_for("index"))

        except ValueError as error:

            db.session.rollback()
            flash(str(error), "error")

        except Exception:

            db.session.rollback()
            app.logger.exception("Saving expense failed")

            flash("Could not save the expense.", "error")
    data = {
        "merchant": pending.merchant or "",
        "expense_date": (
            pending.expense_date.isoformat()
            if pending.expense_date else ""
        ),
        "amount": (
            str(pending.amount)
            if pending.amount is not None else ""
        ),
        "currency": pending.currency or "USD",
        "category": pending.category or "Other"
    }

    items = pending.items_json or []

    return render_template(
        "review.html",
        data=data,
        items=items,
        categories=CATEGORIES
    )
    


# --------------------------------
# 7. EXPORT TO EXCEL
# --------------------------------

@app.route("/export")
def export():

    expenses = Expense.query.order_by(
        Expense.expense_date.desc()
    ).all()

    if not expenses:
        flash("No expenses to export yet.", "error")
        return redirect(url_for("index"))

    rows = [
        {
            "Merchant": expense.merchant,
            "Date": expense.expense_date,
            "Amount": float(expense.amount),
            "Currency": expense.currency,
            "Category": expense.category,
            "Created At": expense.created_at
        }
        for expense in expenses
    ]

    df = pd.DataFrame(rows)

    output = BytesIO()

    with pd.ExcelWriter(
        output,
        engine="openpyxl"
    ) as writer:

        df.to_excel(
            writer,
            index=False,
            sheet_name="Expenses"
        )

    output.seek(0)

    return send_file(
        output,
        as_attachment=True,
        download_name="receipt_expenses.xlsx",
        mimetype=(
            "application/vnd.openxmlformats-officedocument."
            "spreadsheetml.sheet"
        )
    )


# --------------------------------
# 8. INITIALIZE DATABASE
# --------------------------------

with app.app_context():
    db.create_all()


# --------------------------------
# 9. RUN APPLICATION
# --------------------------------

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
