from django.shortcuts import render, redirect
from django.contrib.auth import login, logout, authenticate
from django.contrib.auth.models import User
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.mail import send_mail
from django.utils import timezone
import random
from django.db.models import Sum, Count
from django.http import JsonResponse

# Models
from transactions.models import Transaction
from assistance.models import FinancialProfile, AssistanceResult, SmartSuggestion
from users.models import UserProfile

# Gmail Utils
from emails.utils import gmail_authenticate
from emails.gmail_auth import gmail_authenticate, get_latest_emails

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
            user.save()
            # Create an empty UserProfile for this new user
            UserProfile.objects.get_or_create(user=user, email=user.email, name=user.username)
            messages.success(request, "✅ Account created successfully. Please login.")
            return redirect("login")
        except Exception as e:
            messages.error(request, f"Error creating account: {str(e)}")
            return redirect("signup")

    return render(request, "users/signup.html")


# ------------------- Login (Email+OTP or Username+Password) -------------------
def login_view(request):
    if request.method == "POST":
        username = request.POST.get("username")
        password = request.POST.get("password")
        email = request.POST.get("email")

        # Case 1: Username + password login
        if username and password:
            user = authenticate(request, username=username, password=password)
            if user:
                login(request, user)
                _check_profile_and_send_email(user)  # ✅ check completeness + email
                return redirect("dashboard")
            else:
                messages.error(request, "Incorrect username or password.")
                return redirect("login")

        # Case 2: Email login (OTP flow)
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

        if otp_expiry and timezone.now() > timezone.datetime.fromisoformat(otp_expiry):
            messages.error(request, "⏳ OTP expired. Please request a new one.")
            request.session.pop("otp", None)
            request.session.pop("user_id", None)
            request.session.pop("otp_expiry", None)
            return redirect("login")

        if session_otp and input_otp == session_otp:
            try:
                user = User.objects.get(id=user_id)
                login(request, user)
                _check_profile_and_send_email(user)  # ✅ check completeness
                request.session.pop("otp", None)
                request.session.pop("user_id", None)
                request.session.pop("otp_expiry", None)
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
    if user_id:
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
    else:
        messages.error(request, "Session expired. Please login again.")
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
            messages.success(request, "Email updated successfully!")
            return redirect("profile")
        else:
            messages.error(request, "Please provide a valid email.")
    return render(request, "users/update_email.html")


# ------------------- Dashboard -------------------
@login_required(login_url="login")
def dashboard_view(request):
    profile, _ = UserProfile.objects.get_or_create(user=request.user)

    if not profile.is_complete():
        messages.warning(request, "⚠️ Your profile is incomplete. Please update it.")

    # ✅ Fetch last 5 smart suggestions
    suggestions = SmartSuggestion.objects.filter(user=request.user).order_by("-created_at")[:5]

    # Pass profile info + suggestions
    context = {
        "profile": profile,
        "income": profile.income or 0.0,
        "gmail_connected": request.session.get("gmail_connected", False),
        "latest_emails": request.session.get("latest_emails", []),
        "suggestions": suggestions,
    }
    return render(request, "users/dashboard.html", context)


@login_required
def get_dashboard_data(request):
    user = request.user
    transactions = Transaction.objects.filter(user=user)

    # Filter by period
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
    if total_spending > (0.7 * total_income) and total_income > 0:
        alerts.append("⚠️ High spending: over 70% of your income.")
    fraud_count = transactions.filter(is_fraud=True).count()
    if fraud_count > 0:
        alerts.append(f"⚠️ {fraud_count} fraud transactions detected!")
    if savings < 0:
        alerts.append("⚠️ Overspending: savings are negative.")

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


# ------------------- Logout -------------------
@login_required
def logout_view(request):
    logout(request)
    messages.success(request, "✅ Logged out successfully.")
    return redirect("login")


# ------------------- Profile -------------------
@login_required
def profile_view(request):
    profile, _ = UserProfile.objects.get_or_create(user=request.user, defaults={
        "email": request.user.email,
        "name": request.user.username
    })

    if request.method == "POST":
        u_form = UserUpdateForm(request.POST, instance=request.user)
        p_form = ProfileUpdateForm(request.POST, request.FILES, instance=profile)
        if u_form.is_valid() and p_form.is_valid():
            u_form.save()
            p_form.save()

            # ✅ Send confirmation email after profile update
            try:
                send_mail(
                    subject="Profile Updated",
                    message="Hello, your profile has been updated successfully.",
                    from_email="noreply@financesystem.com",
                    recipient_list=[request.user.email],
                    fail_silently=True,
                )
            except Exception:
                pass

            messages.success(request, "✅ Profile updated successfully! Confirmation email sent.")
            return redirect("profile")
        else:
            messages.error(request, "❌ Please correct the errors below.")
    else:
        u_form = UserUpdateForm(instance=request.user)
        p_form = ProfileUpdateForm(instance=profile)

    return render(request, "users/profile.html", {"u_form": u_form, "p_form": p_form, "profile": profile})


# ------------------- Assistance -------------------
@login_required
def assistance_view(request):
    return redirect("assist_home")


# ------------------- Connect Gmail -------------------
@login_required
def connect_gmail(request):
    try:
        service = gmail_authenticate(request.user)
        if service:
            messages.success(request, "✅ Gmail connected successfully!")
            request.session["gmail_connected"] = True
        else:
            messages.error(request, "❌ Failed to connect Gmail.")
    except Exception as e:
        messages.error(request, f"Error connecting Gmail: {str(e)}")
    return redirect("dashboard")


# ------------------- Fraud Check -------------------
@login_required
def fraud_check_view(request):
    return render(request, "fraud/fraud_check.html")


def fraud_alerts(request):
    return render(request, "users/fraud_alerts.html")


def reports(request):
    return render(request, "users/reports.html")


def settings(request):
    return render(request, "users/settings.html")


# ------------------- Private Helper -------------------
def _check_profile_and_send_email(user):
    """Send reminder email if profile incomplete after login"""
    try:
        profile = user.profile
        if not profile.is_complete():
            send_mail(
                subject="Complete Your Profile",
                message="Hello, your profile is incomplete. Please update it with your name, phone, income, and profile photo.",
                from_email="noreply@financesystem.com",
                recipient_list=[user.email],
                fail_silently=True,
            )
    except UserProfile.DoesNotExist:
        pass