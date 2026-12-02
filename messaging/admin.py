from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.http import FileResponse
from django.shortcuts import get_object_or_404
from django.urls import path, reverse
from django.utils.html import format_html

from .models import Conversation, Message, MessageImage


@admin.register(Conversation)
class ConversationAdmin(admin.ModelAdmin):
    list_display = (
        "conversation_uid",
        "buyer",
        "seller",
        "listing",
        "last_message_at",
    )
    readonly_fields = ("conversation_uid",)

    def get_form(self, request, obj=None, **kwargs):
        form = super().get_form(request, obj, **kwargs)
        if "listing" in form.base_fields:
            form.base_fields["listing"].required = obj is None
        return form


@admin.register(Message)
class MessageAdmin(admin.ModelAdmin):
    list_display = (
        "conversation_uid",
        "conversation",
        "sender",
        "body_text",
        "is_read",
        "sent_at",
    )
    list_filter = ("is_read",)

    class MessageImageInline(admin.TabularInline):
        """Read-only, so staff can see images attached to a reported message."""

        model = MessageImage
        extra = 0
        can_delete = False
        fields = ("preview", "content_type", "created_at")
        readonly_fields = fields

        def has_add_permission(self, request, obj=None):
            return False

        @admin.display(description="Image")
        def preview(self, image):
            url = reverse("admin:messaging_messageimage_file", args=[image.pk])
            return format_html('<a href="{0}" target="_blank" rel="noopener">'
                               '<img src="{0}" alt="" style="max-height:160px;max-width:240px"></a>', url)

    def get_inlines(self, request, obj):
        return (self.MessageImageInline,) if obj else ()

    def get_urls(self):
        # Message images are private files, so staff view them through the admin.
        return [
            path("image/<uuid:image_id>/", self.admin_site.admin_view(self.image_file),
                 name="messaging_messageimage_file"),
        ] + super().get_urls()

    def image_file(self, request, image_id):
        if not self.has_view_permission(request):
            raise PermissionDenied
        image = get_object_or_404(MessageImage, pk=image_id)
        response = FileResponse(image.file.open("rb"), content_type=image.content_type)
        response["Cache-Control"] = "private, no-store"
        response["X-Content-Type-Options"] = "nosniff"
        return response

    @admin.display(description="Conversation ID")
    def conversation_uid(self, obj):
        return obj.conversation.conversation_uid
