import uuid

from django.db import models


class Category(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=80, unique=True)
    color = models.CharField(max_length=7, default='#6366f1', help_text='Hex color')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']
        verbose_name_plural = 'Categories'

    def __str__(self):
        return self.name


class Statement(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    original_filename = models.CharField(max_length=255, blank=True)

    period_start = models.DateField(null=True, blank=True)
    period_end = models.DateField(null=True, blank=True)
    statement_date = models.DateField(null=True, blank=True)

    old_balance = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    new_balance = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    interest_amount = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    credit_limit = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    available = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    min_payment = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    due_date = models.DateField(null=True, blank=True)

    has_refunds = models.BooleanField(default=False)
    refund_count = models.PositiveIntegerField(default=0)
    has_currency_issue = models.BooleanField(default=False)
    currency_issue_count = models.PositiveIntegerField(default=0)
    has_interest = models.BooleanField(default=False)

    interest_warning_dismissed = models.BooleanField(default=False)
    refund_warning_dismissed = models.BooleanField(default=False)
    currency_warning_dismissed = models.BooleanField(default=False)

    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-period_start', '-statement_date', '-uploaded_at']

    def __str__(self):
        if self.period_start and self.period_end:
            return f'{self.period_start:%d.%m.%Y} – {self.period_end:%d.%m.%Y}'
        return f'Statement #{self.pk}'

    @property
    def total(self):
        return sum((c.amount for c in self.costs.all() if c.amount is not None), start=0)


class Cost(models.Model):
    SOURCE_PDF = 'pdf'
    SOURCE_MANUAL = 'manual'
    SOURCE_CHOICES = [
        (SOURCE_PDF, 'From PDF'),
        (SOURCE_MANUAL, 'Manual'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    statement = models.ForeignKey(
        Statement, on_delete=models.CASCADE, related_name='costs', null=True, blank=True
    )
    category = models.ForeignKey(
        Category, on_delete=models.SET_NULL, related_name='costs', null=True, blank=True
    )

    date = models.DateField()
    name = models.CharField(max_length=255)
    location = models.CharField(max_length=120, blank=True, null=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)

    note = models.TextField(blank=True, null=True)

    # When a PDF row's merchant signature matches multiple categories in the DB,
    # we don't auto-assign — instead we list the candidate names here so the UI
    # can prompt the user to pick.
    category_suggestions = models.CharField(max_length=255, blank=True, default='')

    source = models.CharField(max_length=10, choices=SOURCE_CHOICES, default=SOURCE_MANUAL)
    is_interest = models.BooleanField(default=False)
    is_refund = models.BooleanField(default=False)
    needs_currency_fix = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-date', '-id']

    def __str__(self):
        return f'{self.date:%d.%m.%Y} {self.name} {self.amount}'
