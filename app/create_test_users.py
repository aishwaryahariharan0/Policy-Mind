
import getpass

from app.auth_service import create_user


def main():
    print("PolicyMind - Create HR and Employee Test Accounts")

    accounts = [
        ("HR", "HR"),
        ("Employee", "Employee"),
    ]

    for role_name, label in accounts:
        print(f"\n--- Create {label} Account ---")

        full_name = input(f"{label} full name: ").strip()
        email = input(f"{label} email: ").strip().lower()
        password = getpass.getpass(f"{label} password (hidden): ")
        confirm_password = getpass.getpass("Confirm password: ")

        if not full_name or not email or not password:
            print("Name, email, and password are required. Skipping.")
            continue

        if password != confirm_password:
            print("Passwords do not match. Skipping this account.")
            continue

        try:
            user_id = create_user(
                full_name=full_name,
                email=email,
                password=password,
                role_name=role_name,
            )
            print(
                f"{label} account created successfully. "
                f"User ID: {user_id}"
            )

        except ValueError as error:
            print(f"Could not create {label} account: {error}")


if __name__ == "__main__":
    main()
