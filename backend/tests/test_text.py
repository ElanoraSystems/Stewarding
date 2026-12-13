from app.text import plural


def test_plural_puts_the_word_in_the_right_number():
    assert plural(0, "task") == "0 tasks" and plural(1, "task") == "1 task" and plural(14, "task") == "14 tasks"
    assert plural(1, "delivery", "deliveries") == "1 delivery" and plural(2, "delivery", "deliveries") == "2 deliveries"
