import functools
import json
import os
import uuid
from datetime import datetime
from flask import (
    Flask,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_sqlalchemy import SQLAlchemy
from werkzeug.utils import secure_filename

app = Flask(__name__)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
RECEIPTS_FOLDER = os.path.join(BASE_DIR, "static", "uploads", "receipts")
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}

os.makedirs(RECEIPTS_FOLDER, exist_ok=True)

# Security & Admin Config (Live par Environment Variables mein set karein)
app.secret_key = os.environ.get("SECRET_KEY", "velouraa-change-this-secret-key-2026")
app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024  # 5 MB max receipt size
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "VelouraaAdmin123")

# Database Config (Render/Cloud PostgreSQL ya local SQLite fallback)
database_url = os.environ.get("DATABASE_URL", "").strip()
if database_url.startswith("postgres://"):
    database_url = database_url.replace("postgres://", "postgresql://", 1)

app.config["SQLALCHEMY_DATABASE_URI"] = database_url or f"sqlite:///{os.path.join(BASE_DIR, 'velouraa.db')}"
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

db = SQLAlchemy(app)


class Order(db.Model):
    __tablename__ = "orders"

    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.String(32), unique=True, nullable=False, index=True)
    created_at = db.Column(db.String(32), nullable=False)
    verified_at = db.Column(db.String(32), nullable=True)

    customer_name = db.Column(db.String(120), nullable=False)
    phone = db.Column(db.String(40), nullable=False)
    city = db.Column(db.String(80), nullable=False)
    address = db.Column(db.Text, nullable=False)

    payment_method = db.Column(db.String(60), nullable=False)
    transaction_id = db.Column(db.String(120), nullable=True)

    items_json = db.Column(db.Text, nullable=False)
    subtotal = db.Column(db.Integer, nullable=False)
    delivery_fee = db.Column(db.Integer, nullable=False)
    grand_total = db.Column(db.Integer, nullable=False)

    receipt_url = db.Column(db.String(255), nullable=False)
    status = db.Column(db.String(40), nullable=False, default="Pending Verification")

    def to_dict(self):
        try:
            parsed_items = json.loads(self.items_json)
        except (json.JSONDecodeError, TypeError):
            parsed_items = []

        if not isinstance(parsed_items, list):
            parsed_items = []

        return {
            "order_id": self.order_id,
            "created_at": self.created_at,
            "verified_at": self.verified_at,
            "customer_name": self.customer_name,
            "phone": self.phone,
            "city": self.city,
            "address": self.address,
            "payment_method": self.payment_method,
            "transaction_id": self.transaction_id or "",
            "items": parsed_items,
            "subtotal": self.subtotal,
            "delivery_fee": self.delivery_fee,
            "grand_total": self.grand_total,
            "receipt_url": self.receipt_url,
            "status": self.status,
        }


with app.app_context():
    db.create_all()


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def is_valid_image_bytes(file_storage):
    header = file_storage.stream.read(16)
    file_storage.stream.seek(0)
    if not header:
        return False
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return True
    if header.startswith(b"\xff\xd8\xff"):
        return True
    if header.startswith(b"RIFF") and b"WEBP" in header[:16]:
        return True
    return False


def admin_required(view_func):
    @functools.wraps(view_func)
    def wrapped(*args, **kwargs):
        if not session.get("velouraa_admin"):
            return redirect(url_for("admin_login"))
        return view_func(*args, **kwargs)

    return wrapped


@app.errorhandler(413)
def file_too_large(e):
    return jsonify({"error": "Receipt image 5 MB se bari nahi honi chahiye."}), 413


@app.route("/")
def home():
    return render_template("index.html")


@app.route("/login", methods=["GET", "POST"])
def admin_login():
    error = None
    if request.method == "POST":
        entered = (request.form.get("password") or "").strip()
        if entered and entered == ADMIN_PASSWORD:
            session["velouraa_admin"] = True
            return redirect(url_for("orders_dashboard"))
        error = "Galat password. Dobara try karein."
    return render_template("login.html", error=error)


@app.route("/logout", methods=["POST"])
def admin_logout():
    session.pop("velouraa_admin", None)
    return redirect(url_for("admin_login"))


@app.route("/api/orders", methods=["POST"])
def create_order():
    name = (request.form.get("customer_name") or "").strip()
    phone = (request.form.get("phone") or "").strip()
    city = (request.form.get("city") or "").strip()
    address = (request.form.get("address") or "").strip()
    payment_method = (request.form.get("payment_method") or "Advance Transfer").strip()
    transaction_id = (request.form.get("transaction_id") or "").strip()
    items_raw = request.form.get("items") or "[]"

    try:
        delivery_fee = int(request.form.get("delivery_fee") or 0)
    except (ValueError, TypeError):
        return jsonify({"error": "Invalid delivery charges."}), 400

    try:
        items = json.loads(items_raw)
    except json.JSONDecodeError:
        items = []

    if not name or not phone or not address or not isinstance(items, list) or not items:
        return jsonify({"error": "Please fill all required fields and add at least one item."}), 400

    receipt_file = request.files.get("receipt")
    if not receipt_file or not receipt_file.filename:
        return jsonify({"error": "Please upload advance payment receipt screenshot."}), 400

    if not allowed_file(receipt_file.filename) or not is_valid_image_bytes(receipt_file):
        return jsonify({"error": "Please upload a valid PNG, JPG, JPEG, or WEBP receipt image."}), 400

    ext = receipt_file.filename.rsplit(".", 1)[1].lower()
    unique_name = f"{uuid.uuid4().hex[:10]}.{ext}"
    safe_name = secure_filename(unique_name)
    save_path = os.path.join(RECEIPTS_FOLDER, safe_name)
    receipt_file.save(save_path)

    subtotal = sum(int(item.get("price", 0)) * int(item.get("qty", 1)) for item in items)
    grand_total = subtotal + delivery_fee

    new_order = Order(
        order_id=f"VLR-{uuid.uuid4().hex[:6].upper()}",
        created_at=datetime.now().strftime("%Y-%m-%d %H:%M"),
        customer_name=name,
        phone=phone,
        city=city,
        address=address,
        payment_method=payment_method,
        transaction_id=transaction_id,
        items_json=json.dumps(items, ensure_ascii=False),
        subtotal=subtotal,
        delivery_fee=delivery_fee,
        grand_total=grand_total,
        receipt_url=url_for("static", filename=f"uploads/receipts/{safe_name}"),
        status="Pending Verification",
    )

    db.session.add(new_order)
    db.session.commit()

    return jsonify(
        {
            "order_id": new_order.order_id,
            "status": new_order.status,
            "grand_total": grand_total,
            "message": "Receipt received! Your order is Pending Verification until confirmed by Velouraa.",
        }
    ), 201


@app.route("/orders")
@admin_required
def orders_dashboard():
    status_filter = (request.args.get("status") or "All").strip()
    all_rows = Order.query.order_by(Order.id.desc()).all()
    all_orders = [row.to_dict() for row in all_rows]

    counts = {
        "All": len(all_orders),
        "Pending Verification": sum(1 for o in all_orders if o.get("status") == "Pending Verification"),
        "Confirmed": sum(1 for o in all_orders if o.get("status") == "Confirmed"),
        "Rejected": sum(1 for o in all_orders if o.get("status") == "Rejected"),
    }

    if status_filter in {"Pending Verification", "Confirmed", "Rejected"}:
        filtered_orders = [o for o in all_orders if o.get("status") == status_filter]
    else:
        status_filter = "All"
        filtered_orders = all_orders

    return render_template(
        "orders.html",
        orders=filtered_orders,
        counts=counts,
        active_status=status_filter,
    )


@app.route("/orders/<order_id>/confirm", methods=["POST"])
@admin_required
def confirm_order(order_id):
    order = Order.query.filter_by(order_id=order_id).first()
    if order:
        order.status = "Confirmed"
        order.verified_at = datetime.now().strftime("%Y-%m-%d %H:%M")
        db.session.commit()
    return redirect(url_for("orders_dashboard"))


@app.route("/orders/<order_id>/reject", methods=["POST"])
@admin_required
def reject_order(order_id):
    order = Order.query.filter_by(order_id=order_id).first()
    if order:
        order.status = "Rejected"
        order.verified_at = datetime.now().strftime("%Y-%m-%d %H:%M")
        db.session.commit()
    return redirect(url_for("orders_dashboard"))


if __name__ == "__main__":
    app.run(debug=True)