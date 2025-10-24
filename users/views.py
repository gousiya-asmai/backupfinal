# users/views.py

from django.shortcuts import render, redirect
from django.contrib.auth import login, logout, authenticate
from django.contrib.auth.models import User
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.mail import send_mail
from django.utils import timezone
from django.db.models import Sum, Count
from django.http import JsonResponse
import random

# Models
from transactions.models import Transaction
from assistance.models import SmartSuggestion
from users.models import UserProfile

# Utils (Removed gmail_authenticate)
from users.utils import fetch_latest_emails, fetch_recent_transactions, save_transactions_to_db

# Forms
from users.forms import UserUpdateForm, ProfileUpdateForm


# ------------------- Home -------------------
def home(request):
    return render(request, "users/home.html")


# ------------------- Signup -------------------
def signup_view(request):
    if request.method == "POST":
        username = request.POST.get("username")
        email = request.POST.get("email")
        password1 = request.POST.get("password1")
        password2 = request.POST.get("password2")

        if password1 != password2:
            messages.error(request, "Passwords do not match ❌")
            return redirect("signup")

        if User.objects.filter(username=username).exists():
            messages.error(request, "Username already taken ❌")
            return redirect("signup")

        if User.objects.filter(email=email).exists():
            messages.error(request, "Email already registered ❌")
            return redirect("signup")

        try:
            user = User.objects.create_user(username=username, email=email, password=password1)
            UserProfile.objects.get_or_create(user=user, email=user.email, name=user.username)
            messages.success(request, "✅ Account created successfully. Please login.")
            return redirect("login")
        except Exception as e:
            messages.error(request, f"Error creating account: {str(e)}")
            return redirect("signup")

    return render(request, "users/signup.html")


# ------------------- Login (Username+Password or Email+OTP) -------------------
def login_view(request):
    if request.method == "POST":
        username = request.POST.get("username")
        password = request.POST.get("password")
        email = request.POST.get("email")

        # Username + password login
        if username and password:
            user = authenticate(request, username=username, password=password)
            if user:
                login(request, user)
                _check_profile_and_send_email(user)
                return redirect("dashboard")
            else:
                messages.error(request, "Incorrect username or password.")
                return redirect("login")

        # Email + OTP login
        elif email:
            user_qs = User.objects.filter(email=email)
            if user_qs.exists():
                user = user_qs.first()
                otp = random.randint(100000, 999999)
                request.session["otp"] = str(otp)
                request.session["user_id"] = user.id
                request.session["otp_expiry"] = (timezone.now() + timezone.timedelta(minutes=5)).isoformat()

                try:
                    send_mail(
                        subject="Your Login OTP",
                        message=f"Your OTP for login is: {otp}\n\n(Valid for 5 minutes)",
                        from_email="noreply@financesystem.com",
                        recipient_list=[email],
                        fail_silently=False,
                    )
                    messages.success(request, f"✅ OTP sent to {email}. Please verify.")
                    return redirect("verify_otp")
                except Exception as e:
                    messages.error(request, f"Failed to send OTP: {str(e)}")
                    return redirect("login")
            else:
                messages.error(request, "❌ Email not registered")
                return redirect("login")

    return render(request, "users/login.html")


# ------------------- OTP Verification -------------------
def verify_otp_view(request):
    if request.method == "POST":
        input_otp = request.POST.get("otp")
        session_otp = request.session.get("otp")
        user_id = request.session.get("user_id")
        otp_expiry = request.session.get("otp_expiry")

        # Expiry check
        if otp_expiry and timezone.now() > timezone.datetime.fromisoformat(otp_expiry):
            messages.error(request, "⏳ OTP expired. Please request a new one.")
            for k in ["otp", "user_id", "otp_expiry"]:
                request.session.pop(k, None)
            return redirect("login")

        # OTP match
        if session_otp and input_otp == session_otp:
            try:
                user = User.objects.get(id=user_id)
                login(request, user)
                _check_profile_and_send_email(user)
                for k in ["otp", "user_id", "otp_expiry"]:
                    request.session.pop(k, None)
                return redirect("dashboard")
            except User.DoesNotExist:
                messages.error(request, "User not found. Please login again.")
                return redirect("login")
        else:
            messages.error(request, "❌ Invalid OTP. Try again.")
            return redirect("verify_otp")

    return render(request, "users/verify_otp.html")


# ------------------- Resend OTP -------------------
def resend_otp_view(request):
    user_id = request.session.get("user_id")
    if not user_id:
        messages.error(request, "Session expired. Please login again.")
        return redirect("login")

    try:
        user = User.objects.get(id=user_id)
        otp = random.randint(100000, 999999)
        request.session["otp"] = str(otp)
        request.session["otp_expiry"] = (timezone.now() + timezone.timedelta(minutes=5)).isoformat()

        send_mail(
            subject="Your Login OTP",
            message=f"Your OTP for login is: {otp}\n\n(Valid for 5 minutes)",
            from_email="noreply@financesystem.com",
            recipient_list=[user.email],
            fail_silently=False,
        )
        messages.success(request, f"🔄 OTP resent to {user.email}. Please verify.")
    except User.DoesNotExist:
        messages.error(request, "User session expired. Please login again.")
        return redirect("login")

    return redirect("verify_otp")


# ------------------- Update Email -------------------
@login_required
def update_email_view(request):
    if request.method == "POST":
        new_email = request.POST.get("email")
        if new_email:
            request.user.email = new_email
            request.user.save()
            messages.success(request, "✅ Email updated successfully!")
            return redirect("profile")
        else:
            messages.error(request, "❌ Please provide a valid email.")
    return render(request, "users/update_email.html")


# ------------------- Dashboard -------------------
@login_required(login_url="login")
def dashboard_view(request):
    profile, _ = UserProfile.objects.get_or_create(user=request.user)

    if not profile.is_complete():
        messages.warning(request, "⚠️ Your profile is incomplete. Please update it.")

    suggestions = SmartSuggestion.objects.filter(user=request.user).order_by("-created_at")[:5]

    context = {
        "profile": profile,
        "income": profile.income or 0.0,
        "gmail_connected": request.session.get("gmail_connected", False),
        "latest_emails": request.session.get("latest_emails", []),
        "suggestions": suggestions,
    }
    return render(request, "users/dashboard.html", context)


# ------------------- Dashboard Data (AJAX) -------------------
@login_required
def get_dashboard_data(request):
    user = request.user
    transactions = Transaction.objects.filter(user=user)

    period = request.GET.get("period", "all")
    if period == "7":
        start_date = timezone.now() - timezone.timedelta(days=7)
        transactions = transactions.filter(timestamp__gte=start_date)
    elif period == "30":
        start_date = timezone.now() - timezone.timedelta(days=30)
        transactions = transactions.filter(timestamp__gte=start_date)

    total_spending = transactions.filter(transaction_type="debit").aggregate(Sum("amount"))["amount__sum"] or 0
    total_income = transactions.filter(transaction_type="credit").aggregate(Sum("amount"))["amount__sum"] or 0
    savings = total_income - total_spending

    alerts = []
    if total_income > 0 and total_spending > 0.7 * total_income:
        alerts.append("⚠️ High spending: over 70% of your income.")
    if savings < 0:
        alerts.append("⚠️ Overspending: savings are negative.")
    fraud_count = transactions.filter(is_fraud=True).count()
    if fraud_count:
        alerts.append(f"⚠️ {fraud_count} fraud transactions detected!")

    category_spending = list(
        transactions.filter(transaction_type="debit").values("category").annotate(total=Sum("amount"))
    )

    fraud_stats = list(transactions.values("is_fraud").annotate(count=Count("id")))

    return JsonResponse({
        "income": total_income,
        "spending": total_spending,
        "savings": savings,
        "alerts": alerts,
        "category_spending": category_spending,
        "fraud_stats": fraud_stats,
    })


# ------------------- Connect Gmail -------------------
@login_required
def connect_gmail(request):
    """Fetch Gmail data using users.utils (no gmail_authenticate)"""
    try:
        latest_emails = fetch_latest_emails(request.user, max_results=5)
        transactions = fetch_recent_transactions(request.user, max_results=10)

        if transactions:
            save_transactions_to_db(request.user, transactions)

        request.session["gmail_connected"] = True
        request.session["latest_emails"] = latest_emails
        request.session["gmail_transactions"] = transactions

        messages.success(request, "✅ Gmail connected and data fetched successfully!")
    except Exception as e:
        print("⚠️ Gmail connection error:", e)
        messages.error(request, f"Error connecting Gmail: {str(e)}")

    return redirect("dashboard")


# ------------------- Logout -------------------
@login_required
def logout_view(request):
    logout(request)
    messages.success(request, "✅ Logged out successfully.")
    return redirect("login")


# ------------------- Profile -------------------
@login_required
def profile_view(request):
    profile, _ = UserProfile.objects.get_or_create(
        user=request.user,
        defaults={"email": request.user.email, "name": request.user.username},
    )

    if request.method == "POST":
        u_form = UserUpdateForm(request.POST, instance=request.user)
        p_form = ProfileUpdateForm(request.POST, request.FILES, instance=profile)
        if u_form.is_valid() and p_form.is_valid():
            u_form.save()
            p_form.save()
            messages.success(request, "✅ Profile updated successfully!")
            return redirect("profile")
        else:
            messages.error(request, "❌ Please correct the errors below.")
    else:
        u_form = UserUpdateForm(instance=request.user)
        p_form = ProfileUpdateForm(instance=profile)

    return render(request, "users/profile.html", {"u_form": u_form, "p_form": p_form, "profile": profile})


# ------------------- Misc Pages -------------------
@login_required
def assistance_view(request):
    return redirect("assist_home")


@login_required
def fraud_check_view(request):
    return render(request, "fraud/fraud_check.html")


def fraud_alerts(request):
    return render(request, "users/fraud_alerts.html")


def reports(request):
    return render(request, "users/reports.html")


def settings(request):
    return render(request, "users/settings.html")


# ------------------- Helper -------------------
def _check_profile_and_send_email(user):
    try:
        profile = user.profile
        if not profile.is_complete():
            send_mail(
                subject="Complete Your Profile",
                message="Your profile is incomplete. Please update it.",
                from_email="noreply@financesystem.com",
                recipient_list=[user.email],
                fail_silently=True,
            )
    except UserProfile.DoesNotExist:
        pass
