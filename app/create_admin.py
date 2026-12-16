
import getpass

from app.auth_service import create_user


def main():
    print("PolicyMind - Initial Admin Setup")

    full_name = input("Admin full name: ").strip()
    email = input("Admin email: ").strip().lower()
    password = getpass.getpass("Admin password (hidden): ")
    confirm_password = getpass.getpass("Confirm admin password: ")

    if password != confirm_password:
        print("Passwords do not match.")
        return

    try:
        user_id = create_user(
            full_name=full_name,
            email=email,
            password=password,
            role_name="Admin",
        )
        print(f"Admin account created successfully. User ID: {user_id}")

    except ValueError as error:
        print("Could not create Admin account:", error)


if __name__ == "__main__":
    main()
