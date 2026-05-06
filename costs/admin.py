from django.contrib import admin

from .models import Category, Cost, Statement


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ['name', 'color', 'created_at']
    search_fields = ['name']


@admin.register(Statement)
class StatementAdmin(admin.ModelAdmin):
    list_display = ['__str__', 'period_start', 'period_end', 'new_balance', 'uploaded_at']
    readonly_fields = ['uploaded_at']


@admin.register(Cost)
class CostAdmin(admin.ModelAdmin):
    list_display = ['date', 'name', 'location', 'amount', 'category', 'source', 'is_interest', 'is_refund']
    list_filter = ['category', 'source', 'is_interest', 'is_refund']
    search_fields = ['name', 'location']
    date_hierarchy = 'date'
