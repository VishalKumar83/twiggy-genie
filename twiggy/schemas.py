"""The shape of what each MCP tool returns. MCP clients receive these as the tools' output schemas."""

from typing import Literal

from pydantic import BaseModel, Field


class Dish(BaseModel):
    dish_id: str
    name: str
    veg_type: Literal["veg", "egg", "nonveg"]
    jain_friendly: bool
    spice_level: int = Field(description="0 (none) to 5 (very hot)")
    allergens: list[str]
    price: int = Field(description="Rupees")
    prep_minutes: int
    rating: float
    eta_minutes: int = Field(description="Preparation plus travel to this user")


class MenuDish(Dish):
    allowed_for_user: bool
    blocked_reasons: list[str]


class Restaurant(BaseModel):
    restaurant_id: str
    name: str
    city: str
    cuisine: str
    rating: float
    is_open: bool
    open_hours: str
    price_band: int
    distance_km: float
    travel_minutes: int


class RestaurantMatch(Restaurant):
    matching_dish_count: int
    dishes: list[Dish]


class Hidden(BaseModel):
    allergen: int
    diet: int


class SearchResult(BaseModel):
    total_restaurants: int
    restaurants: list[RestaurantMatch]
    hidden_for_safety: Hidden
    notes: list[str]


class Menu(BaseModel):
    restaurant: Restaurant
    dishes: list[MenuDish]
    hidden_unsafe_dishes: int


class CartItem(BaseModel):
    dish_id: str
    name: str
    quantity: int
    unit_price: int
    line_total: int
    veg_type: str
    spice_level: int
    allergens: list[str]
    added_by: str | None


class CartRestaurant(BaseModel):
    restaurant_id: str
    name: str
    is_open: bool


class Cart(BaseModel):
    items: list[CartItem]
    restaurant: CartRestaurant | None
    total: int
    currency: Literal["INR"]
    item_count: int
    eta_minutes: int | None
    over_budget: bool
    warnings: list[str]


class Preview(BaseModel):
    confirmation_id: str
    expires_at: str
    cart: Cart
    delivery_address: str
    total: int
    requires_second_confirmation: bool
    next_step: str


class OrderItem(BaseModel):
    dish_id: str
    name: str
    quantity: int
    unit_price: int


class Order(BaseModel):
    order_id: str
    status: Literal["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"]
    restaurant_name: str
    items: list[OrderItem]
    total: int
    eta_minutes: int
    delivery_address: str
    placed_at: str
    can_cancel: bool


class Orders(BaseModel):
    orders: list[Order]
