"""Customer credentials: passwords, backend-generated SMS codes and the public website (D-131).

Customer-only by design. The staff sign-in (``strading.staff``, D-082) never imports this
package, and nothing here touches staff tables, Firebase users or IAP (isolation tests in
``tests/test_customer_auth_isolation.py``).
"""
