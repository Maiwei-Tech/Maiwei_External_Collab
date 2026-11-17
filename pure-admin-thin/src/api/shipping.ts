import { http } from "@/utils/http";

export interface ShippingApprovalNotification {
  id: number;
  type: "shipping-approval";
  title: string;
  code: string;
  currentNode: string;
  creator: string;
  createdAt?: string | null;
  status: string;
  description: string;
}

export const fetchShippingNotifications = () =>
  http.request<ShippingApprovalNotification[]>(
    "get",
    "/api/shipping/notifications",
    undefined,
    { skipMenuPermissionStaleRedirect: true }
  );
